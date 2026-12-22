//! Renaming a file shown in File Explorer.
#![cfg_attr(not(windows), allow(dead_code))]

fn ending(name: &str) -> &str {
    name.rfind('.').filter(|i| *i > 0).map_or("", |i| &name[i..])
}

/// Which file in a folder is shown under this name. Explorer hides the endings it knows unless told otherwise.
pub fn shown_as(shown: &str, files: &[String]) -> Result<String, String> {
    let is = |a: &str, b: &str| a.to_lowercase() == b.to_lowercase();
    if let Some(f) = files.iter().find(|f| is(f, shown)) { return Ok(f.clone()); }
    let hidden: Vec<&String> = files.iter().filter(|f| !ending(f).is_empty() && is(f.strip_suffix(ending(f)).unwrap_or(f), shown)).collect();
    match hidden.as_slice() {
        [one] => Ok((*one).clone()),
        [] => Err(format!("no file called \"{shown}\" is in that folder")),
        _ => Err(format!("\"{shown}\" could be {}: nothing was renamed", hidden.iter().map(|f| format!("\"{f}\"")).collect::<Vec<_>>().join(" or "))),
    }
}

/// The whole new name. When the ending is hidden and the new name has none, the file keeps its own.
pub fn new_name(real: &str, shown: &str, wanted: &str) -> Result<String, String> {
    let wanted = wanted.trim();
    if wanted.is_empty() || wanted.contains(['\\', '/', ':', '*', '?', '"', '<', '>', '|']) || wanted.ends_with('.') {
        return Err("a file name cannot be empty, end in a dot or contain \\ / : * ? \" < > |".into());
    }
    let hidden = real.to_lowercase() != shown.to_lowercase();
    Ok(if hidden && ending(wanted).is_empty() { format!("{wanted}{}", ending(real)) } else { wanted.to_string() })
}

#[cfg(windows)]
mod shell {
    use super::*;
    use windows::core::{Interface, PCWSTR};
    use windows::Win32::Foundation::HWND;
    use windows::Win32::System::Com::*;
    use windows::Win32::System::Variant::VARIANT;
    use windows::Win32::UI::Shell::*;

    fn wide(s: &str) -> Vec<u16> { s.encode_utf16().chain([0]).collect() }

    /// The shell wants a single-threaded apartment, so each job gets one of its own.
    fn apart<T: Send + 'static>(job: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
        std::thread::spawn(move || unsafe {
            let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE);
            let r = job();
            CoUninitialize();
            r
        }).join().unwrap_or_else(|_| Err("Windows' file handling failed".into()))
    }

    /// The folders open in this Explorer window, one for each of its tabs.
    unsafe fn folders(h: isize) -> Vec<String> {
        let Ok(open) = CoCreateInstance::<_, IShellWindows>(&ShellWindows, None, CLSCTX_ALL) else { return vec![] };
        (0..open.Count().unwrap_or(0)).filter_map(|i| {
            let w: IWebBrowser2 = open.Item(&VARIANT::from(i)).ok()?.cast().ok()?;
            if w.HWND().ok()?.0 as isize != h { return None; }
            let path = w.Document().ok()?.cast::<IShellFolderViewDual>().ok()?.Folder().ok()?.cast::<Folder2>().ok()?.Self_().ok()?.Path().ok()?.to_string();
            std::path::Path::new(&path).is_dir().then_some(path)
        }).collect()
    }

    /// Rename a file shown in an Explorer window, as Explorer does it: Ctrl+Z there takes it back. Never over another.
    pub fn rename(window: HWND, title: &str, shown: &str, wanted: &str) -> Result<String, String> {
        let (h, title, shown, wanted) = (window.0 as isize, title.to_string(), shown.to_string(), wanted.to_string());
        apart(move || unsafe {
            let list = |f: &String| -> Vec<String> { std::fs::read_dir(f).map(|d| d.flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect()).unwrap_or_default() };
            let mut open = folders(h);
            // The tab in front gives the window its name.
            open.sort_by_key(|f| !std::path::Path::new(f).file_name().is_some_and(|n| title.to_lowercase().starts_with(&n.to_string_lossy().to_lowercase())));
            let first = open.first().ok_or("this window shows no folder on this PC, so rename it with F2 there")?.clone();
            let real = shown_as(&shown, &list(&first))?;
            let new = new_name(&real, &shown, &wanted)?;
            if new == real { return Ok(new); }
            let (from, to) = (std::path::Path::new(&first).join(&real), std::path::Path::new(&first).join(&new));
            if new.to_lowercase() != real.to_lowercase() && to.exists() {
                return Err(format!("there is already a \"{new}\" in that folder: nothing was renamed"));
            }
            let say = |e: windows::core::Error| format!("Windows did not rename it: {}", e.message());
            let work: IFileOperation = CoCreateInstance(&FileOperation, None, CLSCTX_ALL).map_err(say)?;
            work.SetOperationFlags(FOF_ALLOWUNDO | FOFX_ADDUNDORECORD | FOF_NO_UI).map_err(say)?;
            let path = wide(&from.to_string_lossy());
            let item: IShellItem = SHCreateItemFromParsingName(PCWSTR(path.as_ptr()), None).map_err(say)?;
            let name = wide(&new);
            work.RenameItem(&item, PCWSTR(name.as_ptr()), None).map_err(say)?;
            work.PerformOperations().map_err(say)?;
            if list(&first).contains(&new) { Ok(new) } else { Err(format!("\"{real}\" was not renamed")) }
        })
    }
}
#[cfg(windows)]
pub use shell::rename;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_name_with_its_ending_hidden_is_still_the_file() {
        let files: Vec<String> = ["a.txt", "b.txt", "b.md", "Final Report.pdf", "Old", ".env"].map(String::from).to_vec();
        assert_eq!(shown_as("a", &files), Ok("a.txt".into()));
        assert_eq!(shown_as("A.txt", &files), Ok("a.txt".into()));
        assert_eq!(shown_as("final report", &files), Ok("Final Report.pdf".into()));
        assert_eq!(shown_as("Old", &files), Ok("Old".into()));
        assert!(shown_as("b", &files).unwrap_err().contains("b.md"));
        assert!(shown_as("c", &files).is_err());
        // Typed the plain way, the first of these would end up as "renamed.txt.txt".
        assert_eq!(new_name("a.txt", "a", "renamed.txt"), Ok("renamed.txt".into()));
        assert_eq!(new_name("a.txt", "a", "renamed"), Ok("renamed.txt".into()));
        assert_eq!(new_name("a.txt", "a.txt", "renamed"), Ok("renamed".into()));
        assert_eq!(new_name("Old", "Old", "New"), Ok("New".into()));
        for bad in ["", " ", "a/b", "a\\b", "what?", "end."] { assert!(new_name("a.txt", "a", bad).is_err(), "{bad:?}"); }
    }
}
