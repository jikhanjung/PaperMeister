//! The tray icon on Windows, by the Win32 API itself: an icon with a menu (열기, 지금 동기화,
//! 끝내기), its balloon messages, and the end of the session.
//!
//! It runs on a thread of its own with a hidden top-level window and that window's message
//! loop — so it answers while the main window is hidden and draws nothing, and it hears
//! Windows (or an installer's Restart Manager) asking the program to end.

use std::ffi::c_void;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

use pmsync::i18n::tr;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Event {
    Open,
    Sync,
    Quit,
    /// Windows asks whether the program may end (shutdown, logoff, an installer).
    SessionEnding,
    /// It is ending now.
    SessionEnd,
}

type Hwnd = *mut c_void;
type Handle = *mut c_void;
type WndProc = unsafe extern "system" fn(Hwnd, u32, usize, isize) -> isize;

#[repr(C)]
struct WndClassW {
    style: u32,
    wndproc: Option<WndProc>,
    cls_extra: i32,
    wnd_extra: i32,
    instance: Handle,
    icon: Handle,
    cursor: Handle,
    background: Handle,
    menu_name: *const u16,
    class_name: *const u16,
}

#[repr(C)]
#[derive(Default)]
struct Point {
    x: i32,
    y: i32,
}

#[repr(C)]
struct Msg {
    hwnd: Hwnd,
    message: u32,
    wparam: usize,
    lparam: isize,
    time: u32,
    pt: Point,
    private: u32,
}

#[repr(C)]
struct IconInfo {
    is_icon: i32,
    hotspot_x: u32,
    hotspot_y: u32,
    mask: Handle,
    color: Handle,
}

#[repr(C)]
struct NotifyIconDataW {
    cb_size: u32,
    hwnd: Hwnd,
    id: u32,
    flags: u32,
    callback_message: u32,
    icon: Handle,
    tip: [u16; 128],
    state: u32,
    state_mask: u32,
    info: [u16; 256],
    version: u32,
    info_title: [u16; 64],
    info_flags: u32,
    guid: [u32; 4],
    balloon_icon: Handle,
}

#[link(name = "user32")]
unsafe extern "system" {
    fn RegisterClassW(class: *const WndClassW) -> u16;
    fn CreateWindowExW(
        ex_style: u32,
        class: *const u16,
        name: *const u16,
        style: u32,
        x: i32,
        y: i32,
        w: i32,
        h: i32,
        parent: Hwnd,
        menu: Handle,
        instance: Handle,
        param: *const c_void,
    ) -> Hwnd;
    fn DefWindowProcW(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> isize;
    fn GetMessageW(msg: *mut Msg, hwnd: Hwnd, min: u32, max: u32) -> i32;
    fn TranslateMessage(msg: *const Msg) -> i32;
    fn DispatchMessageW(msg: *const Msg) -> isize;
    fn PostMessageW(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> i32;
    fn SendMessageW(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> isize;
    fn PostQuitMessage(code: i32);
    fn DestroyWindow(hwnd: Hwnd) -> i32;
    fn CreatePopupMenu() -> Handle;
    fn AppendMenuW(menu: Handle, flags: u32, id: usize, text: *const u16) -> i32;
    fn TrackPopupMenu(
        menu: Handle,
        flags: u32,
        x: i32,
        y: i32,
        reserved: i32,
        hwnd: Hwnd,
        rect: *const c_void,
    ) -> i32;
    fn DestroyMenu(menu: Handle) -> i32;
    fn SetForegroundWindow(hwnd: Hwnd) -> i32;
    fn GetCursorPos(pt: *mut Point) -> i32;
    fn RegisterWindowMessageW(name: *const u16) -> u32;
    fn CreateIconIndirect(info: *const IconInfo) -> Handle;
    fn GetSystemMetrics(index: i32) -> i32;
}

#[link(name = "gdi32")]
unsafe extern "system" {
    fn CreateBitmap(w: i32, h: i32, planes: u32, bits: u32, data: *const c_void) -> Handle;
    fn DeleteObject(obj: Handle) -> i32;
}

#[link(name = "shell32")]
unsafe extern "system" {
    fn Shell_NotifyIconW(message: u32, data: *const NotifyIconDataW) -> i32;
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetModuleHandleW(name: *const u16) -> Handle;
}

const WM_DESTROY: u32 = 0x0002;
const WM_QUERYENDSESSION: u32 = 0x0011;
const WM_ENDSESSION: u32 = 0x0016;
const WM_CONTEXTMENU: u32 = 0x007B;
const WM_NULL: u32 = 0x0000;
const WM_LBUTTONUP: u32 = 0x0202;
const WM_LBUTTONDBLCLK: u32 = 0x0203;
const WM_RBUTTONUP: u32 = 0x0205;
const WM_APP: u32 = 0x8000;
const WM_TRAY: u32 = WM_APP + 1;
const WM_BALLOON: u32 = WM_APP + 2;
const WM_REMOVE: u32 = WM_APP + 3;
const NIN_BALLOONUSERCLICK: u32 = 0x0400 + 5;
const NIM_ADD: u32 = 0;
const NIM_MODIFY: u32 = 1;
const NIM_DELETE: u32 = 2;
const NIF_MESSAGE: u32 = 0x1;
const NIF_ICON: u32 = 0x2;
const NIF_TIP: u32 = 0x4;
const NIF_INFO: u32 = 0x10;
const NIIF_INFO: u32 = 0x1;
const MF_STRING: u32 = 0x0;
const MF_SEPARATOR: u32 = 0x800;
const TPM_RIGHTBUTTON: u32 = 0x2;
const TPM_NONOTIFY: u32 = 0x80;
const TPM_RETURNCMD: u32 = 0x100;
const SM_CXSMICON: i32 = 49;

struct Shared {
    on_event: Box<dyn Fn(Event) + Send + Sync>,
    balloon: Mutex<Option<String>>,
    hwnd: AtomicUsize,
    icon: AtomicUsize,
    taskbar_created: AtomicUsize,
}

static SHARED: OnceLock<Shared> = OnceLock::new();

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(Some(0)).collect()
}

/// `s` into a fixed UTF-16 field, cut to fit, NUL-ended.
fn fill(field: &mut [u16], s: &str) {
    let text: Vec<u16> = s.encode_utf16().take(field.len() - 1).collect();
    field[..text.len()].copy_from_slice(&text);
    field[text.len()] = 0;
}

fn data(hwnd: Hwnd) -> NotifyIconDataW {
    NotifyIconDataW {
        cb_size: std::mem::size_of::<NotifyIconDataW>() as u32,
        hwnd,
        id: 1,
        flags: 0,
        callback_message: WM_TRAY,
        icon: std::ptr::null_mut(),
        tip: [0; 128],
        state: 0,
        state_mask: 0,
        info: [0; 256],
        version: 0,
        info_title: [0; 64],
        info_flags: 0,
        guid: [0; 4],
        balloon_icon: std::ptr::null_mut(),
    }
}

/// A HICON from RGBA.
unsafe fn make_icon(size: u32) -> Handle {
    let rgba = crate::icon::rgba(size);
    let bgra: Vec<u8> = rgba
        .chunks(4)
        .flat_map(|p| [p[2], p[1], p[0], p[3]])
        .collect();
    let mask_row = size.div_ceil(16) * 2; // monochrome rows are WORD-aligned
    let mask = vec![0u8; (mask_row * size) as usize];
    // SAFETY: the buffers outlive the calls; the bitmaps are freed once the icon has copies.
    unsafe {
        let color = CreateBitmap(size as i32, size as i32, 1, 32, bgra.as_ptr().cast());
        let mono = CreateBitmap(size as i32, size as i32, 1, 1, mask.as_ptr().cast());
        let info = IconInfo {
            is_icon: 1,
            hotspot_x: 0,
            hotspot_y: 0,
            mask: mono,
            color,
        };
        let icon = CreateIconIndirect(&info);
        DeleteObject(color);
        DeleteObject(mono);
        icon
    }
}

unsafe fn add_icon(hwnd: Hwnd) {
    let Some(shared) = SHARED.get() else { return };
    let mut d = data(hwnd);
    d.flags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
    d.icon = shared.icon.load(Ordering::SeqCst) as Handle;
    fill(&mut d.tip, "PaperMeister Sync");
    // SAFETY: a filled-in NOTIFYICONDATAW of the size it says.
    unsafe { Shell_NotifyIconW(NIM_ADD, &d) };
}

unsafe fn menu(hwnd: Hwnd) {
    let (open, sync, quit) = (
        wide(&tr("열기")),
        wide(&tr("지금 동기화")),
        wide(&tr("끝내기")),
    );
    // SAFETY: the strings outlive the menu; the menu is destroyed before returning.
    unsafe {
        let m = CreatePopupMenu();
        AppendMenuW(m, MF_STRING, 1, open.as_ptr());
        AppendMenuW(m, MF_STRING, 2, sync.as_ptr());
        AppendMenuW(m, MF_SEPARATOR, 0, std::ptr::null());
        AppendMenuW(m, MF_STRING, 3, quit.as_ptr());
        let mut pt = Point::default();
        GetCursorPos(&mut pt);
        // Without this the menu does not close when the user clicks elsewhere.
        SetForegroundWindow(hwnd);
        let chosen = TrackPopupMenu(
            m,
            TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
            pt.x,
            pt.y,
            0,
            hwnd,
            std::ptr::null(),
        );
        PostMessageW(hwnd, WM_NULL, 0, 0);
        DestroyMenu(m);
        let event = match chosen {
            1 => Some(Event::Open),
            2 => Some(Event::Sync),
            3 => Some(Event::Quit),
            _ => None,
        };
        if let (Some(e), Some(shared)) = (event, SHARED.get()) {
            (shared.on_event)(e);
        }
    }
}

unsafe extern "system" fn wndproc(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> isize {
    let Some(shared) = SHARED.get() else {
        // SAFETY: the default handling of a message to our window.
        return unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) };
    };
    let tell = |e: Event| (shared.on_event)(e);
    // SAFETY: Win32 calls on our own window, from its own thread.
    unsafe {
        match msg {
            WM_TRAY => {
                match lparam as u32 {
                    WM_LBUTTONUP | WM_LBUTTONDBLCLK | NIN_BALLOONUSERCLICK => tell(Event::Open),
                    WM_RBUTTONUP | WM_CONTEXTMENU => menu(hwnd),
                    _ => {}
                }
                0
            }
            WM_BALLOON => {
                let text = shared
                    .balloon
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .take();
                if let Some(text) = text {
                    let mut d = data(hwnd);
                    d.flags = NIF_INFO;
                    d.info_flags = NIIF_INFO;
                    fill(&mut d.info, &text);
                    fill(&mut d.info_title, "PaperMeister Sync");
                    Shell_NotifyIconW(NIM_MODIFY, &d);
                }
                0
            }
            WM_REMOVE => {
                Shell_NotifyIconW(NIM_DELETE, &data(hwnd));
                DestroyWindow(hwnd);
                0
            }
            WM_DESTROY => {
                PostQuitMessage(0);
                0
            }
            WM_QUERYENDSESSION => {
                tell(Event::SessionEnding);
                1
            }
            WM_ENDSESSION => {
                if wparam != 0 {
                    Shell_NotifyIconW(NIM_DELETE, &data(hwnd));
                    tell(Event::SessionEnd);
                }
                0
            }
            // Explorer started again: the icons were lost with it.
            m if m != 0 && m as usize == shared.taskbar_created.load(Ordering::SeqCst) => {
                add_icon(hwnd);
                0
            }
            _ => DefWindowProcW(hwnd, msg, wparam, lparam),
        }
    }
}

/// The icon in the tray; None if it could not be put there.
pub struct Tray;

impl Tray {
    pub fn start(on_event: impl Fn(Event) + Send + Sync + 'static) -> Option<Tray> {
        let shared = Shared {
            on_event: Box::new(on_event),
            balloon: Mutex::new(None),
            hwnd: AtomicUsize::new(0),
            icon: AtomicUsize::new(0),
            taskbar_created: AtomicUsize::new(0),
        };
        SHARED.set(shared).ok()?;
        let (ready, wait) = std::sync::mpsc::channel();
        std::thread::Builder::new()
            .name("pmsync tray".into())
            .spawn(move || {
                // SAFETY: our own class and window, used on this thread only.
                unsafe {
                    let shared = SHARED.get().expect("set above");
                    let size = GetSystemMetrics(SM_CXSMICON).clamp(16, 64) as u32;
                    shared
                        .icon
                        .store(make_icon(size) as usize, Ordering::SeqCst);
                    let class = wide("PaperMeisterSyncTray");
                    let instance = GetModuleHandleW(std::ptr::null());
                    let wc = WndClassW {
                        style: 0,
                        wndproc: Some(wndproc),
                        cls_extra: 0,
                        wnd_extra: 0,
                        instance,
                        icon: std::ptr::null_mut(),
                        cursor: std::ptr::null_mut(),
                        background: std::ptr::null_mut(),
                        menu_name: std::ptr::null(),
                        class_name: class.as_ptr(),
                    };
                    RegisterClassW(&wc);
                    let title = wide("PaperMeister Sync");
                    // Top-level (not message-only): only those hear that the session ends.
                    let hwnd = CreateWindowExW(
                        0,
                        class.as_ptr(),
                        title.as_ptr(),
                        0,
                        0,
                        0,
                        0,
                        0,
                        std::ptr::null_mut(),
                        std::ptr::null_mut(),
                        instance,
                        std::ptr::null(),
                    );
                    if hwnd.is_null() {
                        let _ = ready.send(false);
                        return;
                    }
                    shared.hwnd.store(hwnd as usize, Ordering::SeqCst);
                    let tc = wide("TaskbarCreated");
                    shared.taskbar_created.store(
                        RegisterWindowMessageW(tc.as_ptr()) as usize,
                        Ordering::SeqCst,
                    );
                    add_icon(hwnd);
                    let _ = ready.send(true);
                    let mut msg = Msg {
                        hwnd: std::ptr::null_mut(),
                        message: 0,
                        wparam: 0,
                        lparam: 0,
                        time: 0,
                        pt: Point::default(),
                        private: 0,
                    };
                    while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {
                        TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                }
            })
            .ok()?;
        wait.recv_timeout(Duration::from_secs(5))
            .ok()
            .filter(|ok| *ok)
            .map(|_| Tray)
    }

    fn hwnd(&self) -> Hwnd {
        SHARED.get().map_or(0, |s| s.hwnd.load(Ordering::SeqCst)) as Hwnd
    }

    /// A balloon message from the icon.
    pub fn notify(&self, text: &str) {
        if let Some(shared) = SHARED.get() {
            *shared.balloon.lock().unwrap_or_else(|e| e.into_inner()) = Some(text.to_owned());
            // SAFETY: a message to our own window; the text is taken from `balloon` there.
            unsafe { PostMessageW(self.hwnd(), WM_BALLOON, 0, 0) };
        }
    }

    /// Take the icon away (before the program ends, or it stays until the mouse passes).
    pub fn remove(&self) {
        // SAFETY: sent, so the icon is gone when this returns.
        unsafe { SendMessageW(self.hwnd(), WM_REMOVE, 0, 0) };
    }
}
