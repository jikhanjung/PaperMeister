//! The window's two languages. Korean is the source text and English a table beside it,
//! as in the Python pmsync 0.5 (`pmsync/i18n.py`, whose table this is, generated from it).
//!
//! ```text
//! t("올림 {n}", &[("n", &3)])  →  "올림 3" or "Uploaded 3"
//! ```
//!
//! The language is the user's choice (preferences `language`); until they choose, the OS
//! decides: Korean for a Korean locale, English otherwise. The command line speaks English.

use std::fmt::Display;
use std::sync::atomic::{AtomicBool, Ordering};

pub const LANGUAGES: [(&str, &str); 2] = [("ko", "한국어"), ("en", "English")];

static ENGLISH: AtomicBool = AtomicBool::new(false);

/// Korean → English, every text the window shows.
pub const EN: &[(&str, &str)] = &[
    ("서버", "Server"),
    ("사용자 ID", "User ID"),
    ("확인", "Check"),
    ("언어", "Language"),
    (
        "서버 주소와 ID를 넣어 주세요.",
        "Enter the server address and your ID.",
    ),
    ("등록되지 않은 ID입니다.", "This ID is not registered."),
    ("서버 오류: {error}", "Server error: {error}"),
    (
        "서버에 닿지 않습니다: {error}",
        "Cannot reach the server: {error}",
    ),
    ("✓ {user} · 서버 {version}", "✓ {user} · server {version}"),
    ("소스", "Sources"),
    ("이름", "Name"),
    ("종류", "Kind"),
    ("위치", "Location"),
    ("마지막 동기화", "Last sync"),
    ("폴더", "Folder"),
    ("폴더 추가", "Add folder"),
    ("Zotero 추가", "Add Zotero"),
    ("빼기", "Remove"),
    (
        "\"{name}\" 이름의 소스가 이미 있습니다.",
        "A source named \"{name}\" already exists.",
    ),
    ("동기화할 폴더", "Folder to sync"),
    ("서버에 보일 이름", "Name on the server"),
    (
        "\"{name}\" 소스를 이 목록에서 뺄까요?\n서버에 이미 올라간 것은 그대로 남습니다.",
        "Remove the source \"{name}\" from this list?\nWhat is already on the server stays there.",
    ),
    (
        "zotero.org/settings/keys 의 userID",
        "the userID at zotero.org/settings/keys",
    ),
    (
        "선택: storage/ 가 있는 Zotero 데이터 폴더",
        "optional: the Zotero data folder (with storage/)",
    ),
    (
        "선택: 컬렉션 이름이나 키, 쉼표로 (비우면 전체)",
        "optional: collection names or keys, comma-separated (empty = all)",
    ),
    ("라이브러리 ID", "Library ID"),
    ("API 키", "API key"),
    ("데이터 폴더", "Data folder"),
    ("컬렉션", "Collections"),
    ("Zotero 데이터 폴더", "Zotero data folder"),
    ("지금 동기화", "Sync now"),
    ("동기화 시작 {time}", "Sync started {time}"),
    ("끝", "Done"),
    ("끝 — 로그를 보세요", "Done — see the log"),
    ("많이 지우는 동기화", "A sync that removes a lot"),
    (
        "\"{name}\" 동기화가 서버의 항목을 절반 넘게 지우려 해서 멈췄습니다.\n폴더가 안 붙어 있거나 컬렉션 설정이 바뀐 것은 아닌지 확인하세요.\n\n정말 지울까요?",
        "The sync of \"{name}\" stopped: it would remove more than half of its items on the server.\nCheck that the folder is attached and the collection setting has not changed.\n\nRemove them anyway?",
    ),
    (
        "  멈춤: 항목 {live}개 중 {removing}개를 지우는 동기화",
        "  Stopped: this sync would remove {removing} of {live} items",
    ),
    ("  실패: {error}", "  Failed: {error}"),
    (
        "  예상하지 못한 오류: {error}",
        "  Unexpected error: {error}",
    ),
    (
        "  항목 {items} (+{added} ~{updated} -{removed}), 올림 {uploaded} ({mb} MB)",
        "  Items {items} (+{added} ~{updated} -{removed}), uploaded {uploaded} ({mb} MB)",
    ),
    (", 실패 {n}", ", failed {n}"),
    (", 여기에 없음 {n}", ", not here {n}"),
    ("새 PDF 지켜보기", "Watch for new PDFs"),
    (
        "새 PDF가 들어오면 저절로 올립니다. 지우거나 바꾼 것은 [지금 동기화]를 눌러야 반영합니다.",
        "New PDFs go up by themselves. What you delete or change waits for [Sync now].",
    ),
    ("Windows를 켤 때 자동으로 시작", "Start with Windows"),
    ("올리기", "Upload"),
    ("지켜보는 중", "Watching"),
    (
        "지켜보기가 올리는 중 — 끝나면 동기화합니다",
        "The watcher is uploading — the sync starts after it",
    ),
    (
        "지켜보려면 먼저 한 번 동기화해야 합니다: {names}\n지금 할까요?",
        "Watching starts after one sync: {names}\nSync now?",
    ),
    (
        "자동 시작을 바꾸지 못했습니다: {error}",
        "Could not change the automatic start: {error}",
    ),
    (
        "새 PDF {n}편을 보냈습니다 (올림 {uploaded}, {mb} MB)",
        "sent {n} new PDFs (uploaded {uploaded}, {mb} MB)",
    ),
    (
        "새 PDF {n}편이 한꺼번에 들어와 멈췄습니다. [올리기]를 누르면 올립니다.",
        "{n} new PDFs at once: held. Press [Upload] to send them.",
    ),
    ("새 PDF {n}편이 기다립니다", "{n} new PDFs are waiting"),
    ("새 PDF {n}편을 올렸습니다.", "Uploaded {n} new PDFs."),
    (
        "[지금 동기화]를 한 번 하면 그 뒤로 새 PDF를 지켜봅니다.",
        "press [Sync now] once; new PDFs are watched for after that.",
    ),
    (
        "닿지 않아 다시 시도합니다: {error}",
        "cannot be reached, trying again: {error}",
    ),
    ("지켜보기 오류: {error}", "watching failed: {error}"),
    (
        "아직 다 받지 않은 것 같아 기다리는 파일 {n}개: {files}",
        "{n} files not complete yet, waiting: {files}",
    ),
    ("없어짐", "Gone"),
    ("옮김", "Moved"),
    ("내용 바뀜", "Edited"),
    ("변경", "Change"),
    ("파일", "File"),
    ("지금 위치", "Now at"),
    (
        "없어지거나 바뀐 파일이 {n}개 있습니다. [지금 동기화]를 누르면 서버에 반영합니다.",
        "{n} files are gone or changed. Press [Sync now] to tell the server.",
    ),
    (
        "서버에 아직 반영하지 않은 변경 {n}개 — [지금 동기화]를 누르면 반영합니다. 없어진 파일은 서버의 이 소스에서도 빠지고, 내용이 바뀐 파일은 새 문서로 처리합니다.",
        "{n} changes the server has not been told of — [Sync now] sends them. A file that is gone leaves this source on the server too; an edited one is processed as a new document.",
    ),
    (
        "계속 지켜봅니다. 끝내려면 이 아이콘의 메뉴에서 [끝내기]를 고르세요.",
        "Still watching. To end it, choose [Quit] from this icon's menu.",
    ),
    ("열기", "Open"),
    ("끝내기", "Quit"),
    ("업데이트", "Update"),
    (
        "새 버전 {version}이 있습니다 (지금 {now}).",
        "Version {version} is available (this is {now}).",
    ),
    (
        "새 버전 {version}이 있습니다. 창에서 [업데이트]를 누르면 설치합니다.",
        "Version {version} is available. Press [Update] in the window to install it.",
    ),
    ("새 버전을 받는 중 {n}%", "Downloading the new version {n}%"),
    (
        "업데이트를 받지 못했습니다: {error}",
        "Could not download the update: {error}",
    ),
    (
        "올리기가 끝나면 설치합니다",
        "It is installed when the upload is done",
    ),
    (
        "설치를 시작하지 못했습니다: {error}",
        "Could not start the installer: {error}",
    ),
    ("  읽는 중: {where}", "  Reading: {where}"),
    ("{name}: 읽는 중", "{name}: reading"),
    ("  해시 계산 {n}개째: {file}", "  Hashing file {n}: {file}"),
    (
        "{name}: 해시 계산 {n} — {file} ({size})",
        "{name}: hashing {n} — {file} ({size})",
    ),
    (
        "  읽음: 항목 {items}, 파일 {files} (새로 해시 {hashed}, 캐시 {cached})",
        "  Read: {items} items, {files} files ({hashed} hashed, {cached} cached)",
    ),
    (", 건너뜀 {n}", ", skipped {n}"),
    ("{name}: 서버에 보내는 중", "{name}: sending to the server"),
    (
        "{name}: 서버에 보내는 중 {done} / {total}",
        "{name}: sending to the server {done} / {total}",
    ),
    (
        "  서버에 새 소스로 등록 (id {id})",
        "  Registered on the server as a new source (id {id})",
    ),
    (
        "  서버 반영: 컬렉션 +{c_added} ~{c_updated} -{c_removed}, 항목 +{i_added} ~{i_updated} -{i_removed} (그대로 {unchanged}), 파일 +{f_added} -{f_removed}, 이미 서버에 있어 연결 {linked}, 서버에 없는 파일 {missing}",
        "  On the server: collections +{c_added} ~{c_updated} -{c_removed}, items +{i_added} ~{i_updated} -{i_removed} ({unchanged} unchanged), files +{f_added} -{f_removed}, {linked} linked to files already there, {missing} files the server lacks",
    ),
    ("  올릴 파일 없음", "  Nothing to upload"),
    (
        "  올리기 시작: {total}개, {size}",
        "  Uploading {total} files, {size}",
    ),
    (
        " (같은 파일이 여러 항목에 있어 한 번만: {n})",
        " (the same file in several items goes once: {n})",
    ),
    (", 여기에 없어 못 올림 {n}", ", {n} not on this computer"),
    (
        "{name}: 올리는 중 0 / {total}",
        "{name}: uploading 0 / {total}",
    ),
    (
        "  Zotero에서 받는 중: {file}",
        "  Fetching from Zotero: {file}",
    ),
    (
        "{name}: 올림 {done} / {total} · {sent} · {rate} MB/s",
        "{name}: uploaded {done} / {total} · {sent} · {rate} MB/s",
    ),
    (" · 남은 시간 약 {left}", " · about {left} left"),
    (
        "  [{done}/{total}] 실패: {file}: {error}",
        "  [{done}/{total}] failed: {file}: {error}",
    ),
    ("  걸린 시간 {elapsed}", "  Took {elapsed}"),
    // The dialogs' buttons: Qt translated its own in the Python window; these are ours.
    ("예", "Yes"),
    ("아니요", "No"),
    ("취소", "Cancel"),
    // Why [지금 동기화] is off (not in 0.5).
    (
        "먼저 서버 주소와 ID를 넣고 [확인]을 누르세요.",
        "First enter the server address and your ID, and press [Check].",
    ),
    (
        "먼저 폴더나 Zotero 라이브러리를 추가하세요.",
        "First add a folder or a Zotero library.",
    ),
    // 0.6.1: [업데이트 확인], and the Zotero dialog's collection tree.
    ("업데이트 확인", "Check for updates"),
    ("업데이트 확인 중…", "Checking for updates…"),
    (
        "최신 버전입니다 ({version}).",
        "This is the newest version ({version}).",
    ),
    (
        "업데이트를 확인하지 못했습니다: {error}",
        "Could not check for updates: {error}",
    ),
    ("컬렉션 불러오기", "Load collections"),
    ("컬렉션을 불러오는 중…", "Loading the collections…"),
    (
        "컬렉션을 불러오지 못했습니다: {error}",
        "Could not load the collections: {error}",
    ),
    ("전체 선택", "Check all"),
    ("전체 해제", "Uncheck all"),
    (
        "불러오지 않고 OK를 누르면 라이브러리 전체를 보냅니다.",
        "OK without loading them sends the whole library.",
    ),
    (
        "라이브러리 전체를 보냅니다. 컬렉션에 들지 않은 항목도 갑니다.",
        "The whole library goes, items in no collection too.",
    ),
    (
        "체크한 컬렉션에 든 항목만 보냅니다. 회색 컬렉션에 바로 든 항목과 컬렉션에 들지 않은 항목은 가지 않습니다.",
        "Only items in the checked collections go. Items directly in a grey collection, or in no collection, do not.",
    ),
    (
        "컬렉션을 하나 이상 체크하세요.",
        "Check at least one collection.",
    ),
    (" · {names} 외 {n}개", " · {names} and {n} more"),
    (
        "이 라이브러리에는 컬렉션이 없습니다.",
        "This library has no collections.",
    ),
    (
        "선택: 비우면 서버에 없는 PDF만 Zotero 웹에서 받습니다",
        "Optional: if empty, PDFs the server lacks come from Zotero's web",
    ),
    (
        "User ID와 API 키는 zotero.org/settings/keys 에 있습니다.",
        "The user ID and the API key are at zotero.org/settings/keys.",
    ),
    ("찾아보기", "Browse"),
    (
        "이 폴더에는 storage 폴더가 없습니다 — Zotero 데이터 폴더가 맞는지 보세요.",
        "This folder has no storage folder — check that it is Zotero's data folder.",
    ),
    // 0.7: the window redrawn.
    ("올리는 중 {done} / {total}", "Uploading {done} of {total}"),
    (
        "네트워크와 서버 주소를 확인하세요. ({error})",
        "Check the network and the server address. ({error})",
    ),
    ("지켜보지 못하는 소스: {name}", "Cannot watch {name}"),
    ("변경 {n}개가 기다립니다", "Changes waiting: {n}"),
    (
        "아직 보내지 않은 소스가 {n}개 있습니다",
        "Sources not sent yet: {n}",
    ),
    (
        "PDF {n}개는 아직 서버에 없습니다. 이 컴퓨터나 Zotero에서 찾지 못한 파일일 수 있습니다.",
        "PDFs not on the server yet: {n}. They may be missing on this computer or in Zotero.",
    ),
    ("마지막 동기화 {time}", "Last synced {time}"),
    ("서버에 연결하는 중", "Connecting to the server"),
    ("동기화하는 중", "Syncing"),
    ("등록되지 않은 ID입니다", "This ID is not registered"),
    (
        "ID를 다시 확인하거나, 서버 관리자에게 등록을 부탁하세요.",
        "Check the ID, or ask the server's administrator to register it.",
    ),
    ("서버에 오류가 있습니다", "The server has an error"),
    ("서버에 닿지 않습니다", "Cannot reach the server"),
    ("서버에 연결하세요", "Connect to your server"),
    (
        "서버 주소와 ID를 넣으면 PDF를 보낼 수 있습니다.",
        "Enter its address and your ID to start sending PDFs.",
    ),
    ("보낼 곳을 추가하세요", "Add something to send"),
    (
        "PDF 폴더나 Zotero 라이브러리를 추가하면 서버로 보냅니다.",
        "Add a folder of PDFs or a Zotero library, and it goes to the server.",
    ),
    ("동기화를 다 마치지 못했습니다", "The sync did not finish"),
    (
        "아래 기록에서 까닭을 보고 [지금 동기화]를 다시 누르세요.",
        "See why in the log below, then press [Sync now] again.",
    ),
    (
        "[지금 동기화]를 누르면 서버에 반영합니다.",
        "Press [Sync now] to send them to the server.",
    ),
    (
        "한꺼번에 많이 들어와서 올리기 전에 여쭙니다.",
        "Many came at once, so it asks before uploading.",
    ),
    (
        "[지금 동기화]를 누르면 처음으로 보냅니다.",
        "Press [Sync now] to send them for the first time.",
    ),
    ("모두 최신입니다", "Everything is up to date"),
    ("새 PDF를 지켜보고 있습니다", "Watching for new PDFs"),
    (
        "그 뒤에 넣은 PDF는 [지금 동기화]를 눌러야 올라갑니다.",
        "PDFs added since then go up when you press [Sync now].",
    ),
    ("연결되었습니다", "Connected"),
    ("다시 연결", "Reconnect"),
    ("서버 연결", "Server connection"),
    ("서버 주소", "Server address"),
    ("설정", "Settings"),
    ("버전", "Version"),
    ("기록", "Log"),
    ("기록 보기", "Show log"),
    ("기록 접기", "Hide log"),
    ("반영을 기다리는 변경", "Changes waiting for a sync"),
    (
        "없어진 파일은 서버의 이 소스에서도 빠지고, 내용이 바뀐 파일은 새 문서로 처리합니다.",
        "A file that is gone leaves this source on the server too; an edited one is processed as a new document.",
    ),
    (
        "PDF가 든 폴더나 Zotero 라이브러리를 고르면, 서버에 없는 파일만 올립니다.",
        "Choose a folder of PDFs or a Zotero library. Only files the server lacks are uploaded.",
    ),
    (
        "지켜보는 중이면 창을 띄우지 않고 트레이에서 시작합니다.",
        "While watching, it starts in the tray without opening the window.",
    ),
    (
        "{user} 계정으로 연결됨. {server} (서버 {version})",
        "Connected as {user}. {server} (server {version})",
    ),
    ("아직 보내지 않음", "Not sent yet"),
    ("{time} 동기화", "Synced {time}"),
    ("PDF {n}개", "PDFs: {n}"),
    ("PDF {all}개 중 {n}개", "{n} of {all} PDFs"),
    // 0.7.1: the files that could not be sent.
    (
        "새 PDF {n}편을 보냈습니다 ({mb} MB)",
        "Sent {n} new PDFs ({mb} MB)",
    ),
    (
        "{n}편은 올리지 못해 나중에 다시 보냅니다: {files}",
        "{n} failed and will be tried again: {files}",
    ),
    (
        "{n}편은 이 컴퓨터에 없습니다",
        "{n} are not on this computer",
    ),
    (
        "PDF가 아닌 파일 {n}개는 보내지 않았습니다",
        "Not sent because they are not PDFs: {n}",
    ),
    (
        "PDF가 아닌 파일 {n}개는 보내지 않았습니다. 창에서 목록을 볼 수 있습니다.",
        "Not sent because they are not PDFs: {n}. The window has the list.",
    ),
    (", PDF가 아님 {n}", ", not PDFs {n}"),
    (
        "PDF가 아니라 웹 페이지(HTML)입니다. 웹 필터의 차단 페이지일 수 있습니다.",
        "A web page (HTML), not a PDF. It may be a web filter's block page.",
    ),
    ("빈 파일입니다.", "The file is empty."),
    ("PDF가 아닙니다.", "Not a PDF."),
    ("이 컴퓨터에 없습니다.", "Not on this computer."),
    (
        "올리지 못했습니다. 나중에 다시 보냅니다: {error}",
        "Upload failed. It will be tried again: {error}",
    ),
    (
        "보내지 못한 파일이 {n}개 있습니다",
        "Files that could not be sent: {n}",
    ),
    (
        "아래 [목록 보기]에서 파일과 까닭을 볼 수 있습니다.",
        "Press [Show list] below to see which and why.",
    ),
    (
        "보내지 못한 파일 {n}개",
        "Files that could not be sent: {n}",
    ),
    ("보내지 못한 파일", "Files that could not be sent"),
    ("목록 보기", "Show list"),
    ("목록 복사", "Copy list"),
    ("닫기", "Close"),
    ("Zotero에서 보기", "Show in Zotero"),
    ("폴더 열기", "Open folder"),
    (
        "파일을 고치면 지켜보는 동안에는 저절로, 아니면 다음 동기화 때 보냅니다. PDF가 아닌 파일은 바뀔 때까지 다시 보내지 않습니다.",
        "Once a file is fixed it is sent again by itself while watching, or at the next sync. Files that are not PDFs are left alone until they change.",
    ),
    (
        "    외 {n}개. 전체는 [목록 보기]에 있습니다.",
        "    … and {n} more. [Show list] has them all.",
    ),
];

pub fn set_language(code: &str) {
    ENGLISH.store(code == "en", Ordering::Relaxed);
}

pub fn language() -> &'static str {
    if ENGLISH.load(Ordering::Relaxed) {
        "en"
    } else {
        "ko"
    }
}

/// "ko" for a Korean OS locale, else "en".
pub fn system_language() -> &'static str {
    if locale_name().to_lowercase().starts_with("ko") {
        "ko"
    } else {
        "en"
    }
}

#[cfg(windows)]
fn locale_name() -> String {
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetUserDefaultLocaleName(name: *mut u16, len: i32) -> i32;
    }
    let mut buf = [0u16; 85];
    // SAFETY: the buffer is LOCALE_NAME_MAX_LENGTH long, as the call expects.
    let n = unsafe { GetUserDefaultLocaleName(buf.as_mut_ptr(), buf.len() as i32) };
    String::from_utf16_lossy(&buf[..(n.max(1) - 1) as usize])
}

#[cfg(not(windows))]
fn locale_name() -> String {
    ["LC_ALL", "LC_MESSAGES", "LANG"]
        .iter()
        .find_map(|k| std::env::var(k).ok().filter(|v| !v.is_empty()))
        .unwrap_or_default()
}

/// The text in the window's language, `{name}`s filled in.
pub fn t(text: &str, args: &[(&str, &dyn Display)]) -> String {
    let mut out = if ENGLISH.load(Ordering::Relaxed) {
        EN.iter()
            .find(|(ko, _)| *ko == text)
            .map_or(text, |(_, en)| en)
            .to_owned()
    } else {
        text.to_owned()
    };
    for (name, value) in args {
        out = out.replace(&format!("{{{name}}}"), &value.to_string());
    }
    out
}

/// `t` with nothing to fill in.
pub fn tr(text: &str) -> String {
    t(text, &[])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn korean_is_the_text_and_english_the_table() {
        let _lock = crate::TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        set_language("ko");
        assert_eq!(
            t("올림 {done} / {total}", &[("done", &1), ("total", &2)]),
            "올림 1 / 2"
        );
        set_language("en");
        assert_eq!(
            t("새 PDF {n}편을 올렸습니다.", &[("n", &3)]),
            "Uploaded 3 new PDFs."
        );
        assert_eq!(tr("모르는 말"), "모르는 말");
        set_language("ko");
    }

    #[test]
    fn every_english_text_names_what_its_korean_does() {
        for (ko, en) in EN {
            let names = |s: &str| {
                let mut v: Vec<String> = s
                    .split('{')
                    .skip(1)
                    .filter_map(|p| p.split_once('}'))
                    .map(|p| p.0.to_owned())
                    .collect();
                v.sort();
                v
            };
            assert_eq!(names(ko), names(en), "{ko}");
        }
    }
}
