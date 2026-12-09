/**
 * v-3 배당 투자(가상) - 구글 시트 7_Dividend_Sim 저장용 Apps Script
 *
 * 설치 (한 번만):
 *  1. 구글 시트(5_MA_Scalp_Sim, 6_Weekly_Swing_Sim이 있는 그 스프레드시트)를 연다.
 *  2. 메뉴 [확장 프로그램] → [Apps Script] → 이 파일 내용을 통째로 붙여 넣고 저장.
 *  3. [배포] → [새 배포] → 유형 "웹 앱"
 *       - 다음 사용자로 실행: 나
 *       - 액세스 권한: 모든 사용자
 *     → [배포] → 권한 승인 → 나오는 "웹 앱 URL"(https://script.google.com/macros/s/…/exec)을 복사.
 *  4. 그 URL을 Claude에게 알려 주면 페이지와 텔레그램 알림에 연결한다.
 *
 * 저장 형식 (7_Dividend_Sim 탭, 없으면 자동 생성):
 *   입력일시(KST) | 이름(me/son/daughter) | 납입월(YYYY-MM) | 금액(원) | 메모
 *
 * 경제 교육용 가상 기록이라 PIN 없이 누구나 입력 가능 (2026-12-09 결정).
 */

var SHEET_NAME = '7_Dividend_Sim';
var HEADER = ['입력일시(KST)', '이름', '납입월', '금액(원)', '메모'];
var PEOPLE = ['me', 'son', 'daughter'];

function sheet_() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sh = ss.getSheetByName(SHEET_NAME);
  if (!sh) {
    sh = ss.insertSheet(SHEET_NAME);
  }
  if (sh.getLastRow() === 0) {
    sh.appendRow(HEADER);
  }
  return sh;
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function readAll_() {
  var sh = sheet_();
  var last = sh.getLastRow();
  if (last < 2) return [];
  var rows = sh.getRange(2, 1, last - 1, 5).getValues();
  var out = [];
  for (var i = 0; i < rows.length; i++) {
    var r = rows[i];
    if (!r[1]) continue;
    var ts = r[0] instanceof Date ? Utilities.formatDate(r[0], 'Asia/Seoul', 'yyyy-MM-dd HH:mm') : String(r[0]);
    var month = r[2] instanceof Date ? Utilities.formatDate(r[2], 'Asia/Seoul', 'yyyy-MM') : String(r[2]);
    out.push({ row: i + 2, ts: ts, person: String(r[1]), month: month, amount: Number(r[3]) || 0, memo: String(r[4] || '') });
  }
  return out;
}

/** 조회: GET ?action=list  (페이지와 GitHub Actions 텔레그램 알림이 읽는다) */
function doGet(e) {
  var action = (e && e.parameter && e.parameter.action) || 'list';
  if (action === 'list') {
    return json_({ ok: true, sheet: SHEET_NAME, entries: readAll_() });
  }
  return json_({ ok: false, error: 'unknown action' });
}

/** 입력: POST (본문 JSON) {action:'add', person, month, amount, memo} 또는 {action:'delete', row} */
function doPost(e) {
  try {
    var body = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    var lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      var sh = sheet_();
      if (body.action === 'add') {
        var person = String(body.person || '');
        var amount = Math.round(Number(body.amount) || 0);
        var month = String(body.month || '');
        if (PEOPLE.indexOf(person) < 0) return json_({ ok: false, error: '이름 오류' });
        if (!(amount > 0 && amount <= 100000000)) return json_({ ok: false, error: '금액 오류' });
        if (!/^\d{4}-\d{2}$/.test(month)) return json_({ ok: false, error: '납입월 오류' });
        var now = Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd HH:mm');
        // 납입월은 텍스트로 저장 (시트가 날짜로 바꾸지 않도록 앞에 ' 를 붙임)
        sh.appendRow([now, person, "'" + month, amount, String(body.memo || '').slice(0, 100)]);
        return json_({ ok: true });
      }
      if (body.action === 'delete') {
        // 잘못 입력한 것만 고칠 수 있도록, 오늘(KST) 입력한 행만 지울 수 있다. 지난 기록은 지우지 않는다.
        var row = Number(body.row);
        if (!(row >= 2 && row <= sh.getLastRow())) return json_({ ok: false, error: '행 번호 오류' });
        var cell = sh.getRange(row, 1).getValue();
        var entered = cell instanceof Date ? Utilities.formatDate(cell, 'Asia/Seoul', 'yyyy-MM-dd') : String(cell).slice(0, 10);
        var today = Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd');
        if (entered !== today) return json_({ ok: false, error: '오늘 입력한 기록만 지울 수 있습니다' });
        sh.deleteRow(row);
        return json_({ ok: true });
      }
      return json_({ ok: false, error: 'unknown action' });
    } finally {
      lock.releaseLock();
    }
  } catch (err) {
    return json_({ ok: false, error: String(err) });
  }
}
