//! Starting with Windows: the user's own Run key, read and written as it is (no copy of it in
//! the settings, so taking it off in Windows' own list shows here too). The same value name as
//! the Python pmsync 0.5 (`pmsync/autostart.py`), so a start it turned on carries on.

pub const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
pub const VALUE: &str = "PaperMeisterSync";

pub fn available() -> bool {
    cfg!(windows)
}

/// `"<this program>" --background`.
pub fn command() -> String {
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_default();
    format!("\"{exe}\" --background")
}

#[cfg(windows)]
mod reg {
    use std::ffi::c_void;

    pub type Hkey = *mut c_void;
    pub const HKEY_CURRENT_USER: Hkey = 0x8000_0001u32 as i32 as isize as Hkey;
    pub const KEY_QUERY_VALUE: u32 = 0x0001;
    pub const KEY_SET_VALUE: u32 = 0x0002;
    pub const REG_SZ: u32 = 1;

    #[link(name = "advapi32")]
    unsafe extern "system" {
        pub fn RegOpenKeyExW(
            key: Hkey,
            sub: *const u16,
            options: u32,
            sam: u32,
            out: *mut Hkey,
        ) -> i32;
        pub fn RegCreateKeyExW(
            key: Hkey,
            sub: *const u16,
            reserved: u32,
            class: *const u16,
            options: u32,
            sam: u32,
            security: *const c_void,
            out: *mut Hkey,
            disposition: *mut u32,
        ) -> i32;
        pub fn RegQueryValueExW(
            key: Hkey,
            name: *const u16,
            reserved: *const u32,
            kind: *mut u32,
            data: *mut u8,
            len: *mut u32,
        ) -> i32;
        pub fn RegSetValueExW(
            key: Hkey,
            name: *const u16,
            reserved: u32,
            kind: u32,
            data: *const u8,
            len: u32,
        ) -> i32;
        pub fn RegDeleteValueW(key: Hkey, name: *const u16) -> i32;
        pub fn RegCloseKey(key: Hkey) -> i32;
    }

    pub fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(Some(0)).collect()
    }
}

/// Is the value there, and not empty?
#[cfg(windows)]
pub fn enabled() -> bool {
    use reg::*;
    let (sub, name) = (wide(RUN_KEY), wide(VALUE));
    let mut key: Hkey = std::ptr::null_mut();
    // SAFETY: NUL-terminated wide strings; the key is closed before returning.
    unsafe {
        if RegOpenKeyExW(
            HKEY_CURRENT_USER,
            sub.as_ptr(),
            0,
            KEY_QUERY_VALUE,
            &mut key,
        ) != 0
        {
            return false;
        }
        let mut len = 0u32;
        let found = RegQueryValueExW(
            key,
            name.as_ptr(),
            std::ptr::null(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            &mut len,
        );
        RegCloseKey(key);
        found == 0 && len > 2
    }
}

#[cfg(windows)]
pub fn set_enabled(on: bool) -> std::io::Result<()> {
    use reg::*;
    let (sub, name) = (wide(RUN_KEY), wide(VALUE));
    let mut key: Hkey = std::ptr::null_mut();
    // SAFETY: as above; the data is the command's UTF-16 with its NUL, length in bytes.
    unsafe {
        let made = RegCreateKeyExW(
            HKEY_CURRENT_USER,
            sub.as_ptr(),
            0,
            std::ptr::null(),
            0,
            KEY_SET_VALUE,
            std::ptr::null(),
            &mut key,
            std::ptr::null_mut(),
        );
        if made != 0 {
            return Err(std::io::Error::from_raw_os_error(made));
        }
        let done = if on {
            let data = wide(&command());
            RegSetValueExW(
                key,
                name.as_ptr(),
                0,
                REG_SZ,
                data.as_ptr().cast(),
                (data.len() * 2) as u32,
            )
        } else {
            match RegDeleteValueW(key, name.as_ptr()) {
                2 => 0, // ERROR_FILE_NOT_FOUND: it was off
                other => other,
            }
        };
        RegCloseKey(key);
        if done != 0 {
            return Err(std::io::Error::from_raw_os_error(done));
        }
    }
    Ok(())
}

#[cfg(not(windows))]
pub fn enabled() -> bool {
    false
}

#[cfg(not(windows))]
pub fn set_enabled(_on: bool) -> std::io::Result<()> {
    Err(std::io::Error::new(
        std::io::ErrorKind::Unsupported,
        "only on Windows",
    ))
}
