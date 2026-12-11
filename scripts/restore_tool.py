#!/usr/bin/env python3
"""
실수로 덮어쓴 내부 도구(tools/{TOOL_ID})를 덮어쓰기 직전 버전으로 되돌린다.

Firestore는 문서의 과거 상태를 1시간 동안 보관한다(시점 복구를 켜지 않은 기본 상태).
지금부터 1분씩 거슬러 올라가며 과거 상태를 읽고, 내용이 지금과 달라지는 첫 버전
(= 덮어쓰기 직전 버전)을 찾아 되돌린다. 되돌리기 전에 지금 버전과 찾은 버전을
모두 backup/ 폴더에 파일로 남긴다(워크플로우 결과물로 내려받을 수 있음).

환경변수
  GOOGLE_APPLICATION_CREDENTIALS_JSON : 서비스 계정 키(JSON)
  TOOL_ID   : 되돌릴 도구 (기본 checkup)
  WRONG_MARK: 잘못 올라간 파일에 들어 있는 문구. 이 문구가 없는 버전을 찾는다.
              (비워 두면 '지금과 내용이 다른 첫 버전'을 찾는다)
  DRY_RUN   : 'yes'면 찾기와 백업만 하고 되돌리지는 않는다.
"""
import json, os, sys, datetime, urllib.parse, urllib.request
from google.oauth2 import service_account
import google.auth.transport.requests

TOOL_ID = os.environ.get("TOOL_ID", "checkup").strip() or "checkup"
WRONG_MARK = os.environ.get("WRONG_MARK", "").strip()
DRY_RUN = os.environ.get("DRY_RUN", "no").strip().lower() == "yes"

info = json.loads(os.environ["GOOGLE_APPLICATION_CREDENTIALS_JSON"])
project = info["project_id"]
creds = service_account.Credentials.from_service_account_info(
    info, scopes=["https://www.googleapis.com/auth/datastore"])
creds.refresh(google.auth.transport.requests.Request())
BASE = f"https://firestore.googleapis.com/v1/projects/{project}/databases/(default)/documents/tools/{TOOL_ID}"


def get(read_time=None):
    url = BASE + (("?readTime=" + urllib.parse.quote(read_time)) if read_time else "")
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + creds.token})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise RuntimeError(f"{e.code} {e.read().decode()[:300]}")


def html_of(doc):
    return (doc or {}).get("fields", {}).get("html", {}).get("stringValue", "")


def fname_of(doc):
    return (doc or {}).get("fields", {}).get("filename", {}).get("stringValue", "")


os.makedirs("backup", exist_ok=True)
now_doc = get()
now_html = html_of(now_doc)
open(f"backup/{TOOL_ID}_지금버전.html", "w", encoding="utf-8").write(now_html)
print(f"지금 버전: {fname_of(now_doc)} ({len(now_html)}자), 수정 {now_doc.get('updateTime') if now_doc else '-'}")

now = datetime.datetime.now(datetime.timezone.utc).replace(second=0, microsecond=0)
found = None
for m in range(1, 61):
    t = (now - datetime.timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        d = get(t)
    except RuntimeError as e:
        print(f"{t} 읽기 실패(보관 시간 초과일 수 있음): {e}")
        break
    h = html_of(d)
    bad = (WRONG_MARK and WRONG_MARK in h) or (not WRONG_MARK and h == now_html)
    print(f"{t}  {fname_of(d) or '(없음)'}  {len(h)}자  {'← 잘못된 버전' if bad else '← 이전 버전 발견'}")
    if not bad and h:
        found = (t, d, h)
        break

if not found:
    print("\n1시간 안에서 이전 버전을 찾지 못했습니다. 보관 시간(1시간)이 지났을 수 있습니다.")
    sys.exit(1)

t, d, h = found
open(f"backup/{TOOL_ID}_복구버전.html", "w", encoding="utf-8").write(h)
print(f"\n복구할 버전: {t} 시점, 파일명 {fname_of(d)}, {len(h)}자")

if DRY_RUN:
    print("DRY_RUN=yes 이므로 되돌리지 않고 백업만 남겼습니다.")
    sys.exit(0)

import firebase_admin
from firebase_admin import credentials, firestore
firebase_admin.initialize_app(credentials.Certificate(info))
db = firestore.client()
db.collection("tools").document(TOOL_ID).set({
    "html": h,
    "filename": fname_of(d) or f"{TOOL_ID}.html",
    "size_bytes": len(h.encode("utf-8")),
    "updated_at": firestore.SERVER_TIMESTAMP,
    "updated_by": f"restore ({t} 시점 버전)",
})
print("되돌리기 완료. 사이트를 새로고침하면 이전 건강검진 도구가 보입니다.")
