//! Date and time boxes. Whatever a system shows, an agent reads and writes 2027-03-14, 14:30 or 2027-03-14 14:30.

/// One part of such a box, as the platform finds it. `text` is what it shows now: "05", "PM", or "mm" while it is empty.
#[derive(Clone, Debug)]
pub struct Part<E> { pub el: E, pub name: String, pub text: String, pub range: Option<(f64, f64)> }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind { Year, Month, Day, Hour, Minute, Second, Half }
use Kind::*;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct When { pub date: Option<(u32, u32, u32)>, pub time: Option<(u32, u32, u32)>, month_only: bool }

/// The usual unmistakable ways to write one. 3/4/2027 is a day in March to some and in April to others, so it is not read.
pub fn parse(said: &str) -> Option<When> {
    let s = said.trim().to_lowercase();
    let number = |t: &str, digits: std::ops::RangeInclusive<usize>| if digits.contains(&t.len()) && t.bytes().all(|b| b.is_ascii_digit()) { t.parse::<u32>().ok() } else { None };
    let (day, clock) = match s.split_once(['t', ' ']) { Some((d, c)) if d.contains('-') => (Some(d), Some(c.trim())), _ if s.contains(':') => (None, Some(s.as_str())), _ => (Some(s.as_str()), None) };
    let mut w = When::default();
    if let Some(d) = day {
        let p: Vec<&str> = d.split('-').collect();
        if !(2..=3).contains(&p.len()) { return None; }
        let (y, m) = (number(p[0], 4..=6)?, number(p[1], 1..=2)?);
        let d = if p.len() == 3 { number(p[2], 1..=2)? } else { w.month_only = true; 1 };
        let last = match m { 2 => if y % 4 == 0 && (y % 100 != 0 || y % 400 == 0) { 29 } else { 28 }, 4 | 6 | 9 | 11 => 30, _ => 31 };
        if !(1..=12).contains(&m) || !(1..=last).contains(&d) { return None; }
        w.date = Some((y, m, d));
    }
    if let Some(c) = clock {
        let (c, half) = if let Some(c) = c.strip_suffix("am") { (c, Some(false)) } else if let Some(c) = c.strip_suffix("pm") { (c, Some(true)) } else { (c, None) };
        let p: Vec<&str> = c.trim().split(':').collect();
        if !(2..=3).contains(&p.len()) { return None; }
        let (mut h, m, sec) = (number(p[0], 1..=2)?, number(p[1], 2..=2)?, if p.len() == 3 { number(p[2], 2..=2)? } else { 0 });
        if let Some(late) = half { if !(1..=12).contains(&h) { return None; } h = h % 12 + if late { 12 } else { 0 }; }
        if h > 23 || m > 59 || sec > 59 { return None; }
        w.time = Some((h, m, sec));
    }
    Some(w)
}

/// What each part is: by its name, by how far it goes, or by where it stands, since names come in every language.
pub fn kinds<E>(parts: &[Part<E>]) -> Vec<Option<Kind>> {
    let mut out: Vec<Option<Kind>> = parts.iter().map(|p| {
        let n = p.name.trim().to_lowercase();
        [("year", Year), ("month", Month), ("day", Day), ("hour", Hour), ("minute", Minute), ("second", Second), ("am/pm", Half), ("am", Half)].iter().find(|(w, _)| n.starts_with(w)).map(|k| k.1)
    }).collect();
    let free = |out: &[Option<Kind>], k: Kind| !out.contains(&Some(k));
    let dated = parts.iter().any(|p| p.range.is_some_and(|r| r.1 >= 1000.0 || r.0 == 1.0 && (28.0..=31.0).contains(&r.1)));
    for (i, p) in parts.iter().enumerate() {
        if out[i].is_some() { continue; }
        out[i] = match p.range {
            Some((_, hi)) if hi >= 1000.0 => Some(Year),
            Some((lo, hi)) if lo == 1.0 && (28.0..=31.0).contains(&hi) => Some(Day),
            Some((lo, hi)) if lo == 1.0 && hi == 12.0 => Some(if dated && free(&out, Month) { Month } else { Hour }),
            Some((lo, hi)) if lo == 0.0 && (hi == 23.0 || hi == 11.0) => Some(Hour),
            Some((lo, hi)) if lo == 0.0 && hi == 59.0 => Some(if free(&out, Minute) { Minute } else { Second }),
            Some((_, hi)) if hi <= 2.0 => Some(Half),
            _ if p.text.trim().chars().count() >= 4 => Some(Year),
            _ if !p.text.is_empty() && matches!(p.text.trim().to_lowercase().as_str(), "am" | "pm") => Some(Half),
            _ => None,
        };
    }
    // Beside a year first stands the month, then the day; before one the day goes first, but for where English is American.
    let left: Vec<usize> = (0..out.len()).filter(|i| out[*i].is_none()).collect();
    if let (Some(year), &[a, b]) = (out.iter().position(|k| *k == Some(Year)), &left[..]) {
        let lang = ["LC_ALL", "LC_TIME", "LANG"].iter().find_map(|v| std::env::var(v).ok().filter(|v| !v.is_empty())).unwrap_or_default();
        let (first, second) = if year < a || lang.starts_with("en_US") { (Month, Day) } else { (Day, Month) };
        out[a] = Some(first); out[b] = Some(second);
    }
    out
}

fn half(text: &str) -> Option<u32> { let t = text.trim().to_lowercase().replace('.', ""); match t.as_str() { "am" | "1" => Some(0), "pm" | "2" => Some(1), _ => None } }

impl When {
    /// What to type into this part, and what it then reads. None if nothing was said about it.
    pub fn part(&self, k: Kind, twelve: bool) -> Option<(String, u32)> {
        let (d, t) = (self.date, self.time);
        let two = |n: u32| (format!("{n:02}"), n);
        Some(match k {
            Year => (format!("{:04}", d?.0), d?.0), Month => two(d?.1), Day if self.month_only => return None, Day => two(d?.2),
            Hour if twelve => two((t?.0 + 11) % 12 + 1), Hour => two(t?.0), Minute => two(t?.1), Second => two(t?.2),
            Half => (if t?.0 < 12 { "a" } else { "p" }.into(), t?.0 / 12),
        })
    }
}

pub fn reads(k: Kind, text: &str) -> Option<u32> { if k == Half { half(text) } else { text.trim().parse().ok() } }

/// Nothing if it is empty; a part that is still missing shows as "--".
pub fn said<E>(parts: &[Part<E>]) -> String {
    let kinds = kinds(parts);
    let has = |k: Kind| kinds.contains(&Some(k));
    let get = |k: Kind| kinds.iter().position(|x| *x == Some(k)).and_then(|i| reads(k, &parts[i].text));
    // An empty part of a box can count as 0, which is no month, day or year.
    let show = |k: Kind, wide: usize| match get(k).filter(|n| *n > 0 || matches!(k, Hour | Minute | Second)) { Some(n) => format!("{n:0wide$}"), None => "-".repeat(wide) };
    let mut out = vec![];
    let date: Vec<String> = [(Year, 4), (Month, 2), (Day, 2)].into_iter().filter(|(k, _)| has(*k)).map(|(k, n)| show(k, n)).collect();
    if !date.is_empty() { out.push(date.join("-")); }
    let mut time: Vec<String> = [(Hour, 2), (Minute, 2), (Second, 2)].into_iter().filter(|(k, _)| has(*k)).map(|(k, n)| show(k, n)).collect();
    if let (true, Some(h), Some(late)) = (has(Half), get(Hour), get(Half)) { time[0] = format!("{:02}", h % 12 + 12 * late); }
    if !time.is_empty() { out.push(time.join(":")); }
    let all = out.join(" ");
    if all.bytes().any(|b| b.is_ascii_digit()) { all } else { String::new() }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn part(name: &str, text: &str, range: Option<(f64, f64)>) -> Part<()> { Part { el: (), name: name.into(), text: text.into(), range } }

    #[test]
    fn reads_what_agents_write_and_nothing_ambiguous() {
        assert_eq!(parse("2027-03-14").unwrap().date, Some((2027, 3, 14)));
        assert_eq!(parse("2027-3-4T09:05").unwrap(), When { date: Some((2027, 3, 4)), time: Some((9, 5, 0)), month_only: false });
        assert_eq!(parse(" 2:30 PM").unwrap().time, Some((14, 30, 0)));
        assert_eq!(parse("12:00 am").unwrap().time, Some((0, 0, 0)));
        for bad in ["3/4/2027", "2027-02-30", "25:00", "tomorrow", "", "2027", "13:00 pm"] { assert!(parse(bad).is_none(), "{bad}"); }
    }

    #[test]
    fn parts_are_known_by_name_by_range_or_by_place() {
        let named = [part("Month Arrival", "05", None), part("Day Arrival", "04", None), part("Year Arrival", "2026", None)];
        assert_eq!(said(&named), "2026-05-04");
        let ranged = [part("Tag", "4", Some((1.0, 31.0))), part("Monat", "5", Some((1.0, 12.0))), part("Jahr", "2026", Some((1.0, 275760.0))), part("Stunde", "9", Some((0.0, 23.0))), part("Minute", "7", Some((0.0, 59.0)))];
        assert_eq!(said(&ranged), "2026-05-04 09:07");
        assert_eq!(kinds(&[part("年", "2026", None), part("月", "05", None), part("日", "04", None)]), [Some(Year), Some(Month), Some(Day)]);
        assert_eq!(said(&[part("Hours", "02", None), part("Minutes", "30", None), part("AM/PM", "PM", None)]), "14:30");
        assert_eq!(said(&[part("Month", "mm", None), part("Day", "dd", None), part("Year", "yyyy", None)]), "");
        assert_eq!(said(&[part("Month", "0", Some((1.0, 12.0))), part("Day", "4", None), part("Year", "yyyy", None)]), "--------04");
    }

    #[test]
    fn each_part_is_told_its_own_piece() {
        let w = parse("2027-03-14 15:05").unwrap();
        assert_eq!([w.part(Month, false), w.part(Hour, true), w.part(Hour, false), w.part(Half, true)], [Some(("03".into(), 3)), Some(("03".into(), 3)), Some(("15".into(), 15)), Some(("p".into(), 1))]);
        assert!(parse("2027-03").unwrap().part(Day, false).is_none() && w.part(Second, false) == Some(("00".into(), 0)));
    }
}
