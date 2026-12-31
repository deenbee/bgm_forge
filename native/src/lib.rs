//! Lectura en paralelo del bloque [Music] de los .def de MUGEN.
//!
//! Replica las reglas de scanner.py (configparser y, si falla, el parser
//! tolerante) para que el resultado sea identico. Cuando un archivo se sale
//! de lo que cubre este modulo se devuelve None y lo resuelve scanner.py.
//! Este modulo solo lee: nunca escribe en disco.

use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};

use pyo3::prelude::*;
use rayon::prelude::*;

const KEYS: [&str; 4] = ["bgmusic", "bgmvolume", "bgmloopstart", "bgmloopend"];

/// (bgmusic, bgmvolume, bgmloopstart, bgmloopend, encoding, usa_crlf)
type Parsed = (
    Option<String>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
    &'static str,
    bool,
);

/// Valor de cada clave de KEYS: None = ausente, Some(None) = clave sin valor.
type Values = [Option<Option<String>>; 4];

/// Mismo criterio que str.isspace() de Python.
fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn strip(s: &str) -> &str {
    s.trim_matches(is_space)
}

fn key_index(name: &str) -> Option<usize> {
    KEYS.iter().position(|k| *k == name)
}

/// Decodifica como read_text_with_encoding. UTF-16 se deja a Python.
fn decode(raw: &[u8]) -> Option<(String, &'static str)> {
    if let Some(rest) = raw.strip_prefix(b"\xef\xbb\xbf") {
        return Some((String::from_utf8_lossy(rest).into_owned(), "utf-8-sig"));
    }
    if raw.starts_with(b"\xff\xfe") || raw.starts_with(b"\xfe\xff") {
        return None;
    }
    match std::str::from_utf8(raw) {
        Ok(s) => Some((s.to_owned(), "utf-8")),
        Err(_) => Some((raw.iter().map(|&b| b as char).collect(), "latin-1")),
    }
}

/// Linea sin comentarios: '#' al inicio o ';' en cualquier posicion.
fn clean(line: &str) -> &str {
    let line = strip(line.split(';').next().unwrap_or(""));
    if line.starts_with('#') { "" } else { line }
}

/// "[nombre]" al inicio de la linea; codicioso, como SECTCRE de configparser.
fn section_header(clean: &str) -> Option<&str> {
    let rest = clean.strip_prefix('[')?;
    let end = rest.rfind(']')?;
    (end > 0).then(|| &rest[..end])
}

#[derive(Clone, Copy, PartialEq)]
enum Section {
    None,
    Music,
    Default,
    Other,
}

/// Equivalente a _parse_with_configparser. None = error o sin [Music].
fn parse_ini(text: &str) -> Option<Values> {
    let mut music: Values = Default::default();
    let mut defaults: Values = Default::default();
    let mut music_name: Option<&str> = None;
    let mut section = Section::None;

    for line in text.split('\n') {
        let cl = clean(line);
        if cl.is_empty() {
            continue;
        }
        if let Some(name) = section_header(cl) {
            section = if name == "DEFAULT" {
                Section::Default
            } else if music_name == Some(name) {
                Section::Music
            } else if music_name.is_none() && strip(name).to_lowercase() == "music" {
                music_name = Some(name);
                Section::Music
            } else {
                Section::Other
            };
            continue;
        }
        if section == Section::None {
            return None; // MissingSectionHeaderError
        }
        let (name, value) = match cl.split_once('=') {
            Some((n, v)) => (n, Some(strip(v))),
            None => (cl, None),
        };
        let name = name.trim_end_matches(is_space);
        if name.is_empty() {
            return None; // ParsingError
        }
        let target = match section {
            Section::Music => &mut music,
            Section::Default => &mut defaults,
            _ => continue,
        };
        if let Some(k) = key_index(&name.to_lowercase()) {
            target[k] = Some(value.map(str::to_owned));
        }
    }

    music_name?;
    for (slot, default) in music.iter_mut().zip(defaults) {
        if slot.is_none() {
            *slot = default;
        }
    }
    Some(music)
}

/// Separadores de linea de str.splitlines() de Python.
fn is_line_break(c: char) -> bool {
    matches!(
        c,
        '\n' | '\r' | '\u{0b}' | '\u{0c}' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}'
    )
}

/// Equivalente a _parse_with_fallback. None = no hay claves de musica.
fn parse_tolerant(text: &str) -> Option<Values> {
    let mut out: Values = Default::default();
    let mut in_music = false;
    for line in text.split(is_line_break) {
        let s = strip(line);
        if let Some(name) = s.strip_prefix('[').and_then(|r| r.strip_suffix(']'))
            && !name.is_empty()
            && !name.contains(']')
        {
            if strip(name).to_lowercase() == "music" {
                in_music = true;
            } else if in_music {
                break;
            }
            continue;
        }
        if !in_music || !s.starts_with(|c: char| c.is_ascii_alphabetic()) {
            continue;
        }
        let end = s
            .find(|c: char| !c.is_ascii_alphanumeric() && c != '_')
            .unwrap_or(s.len());
        let rest = s[end..].trim_start_matches(is_space);
        let Some(value) = rest.strip_prefix(['=', ':']) else {
            continue;
        };
        if let Some(k) = key_index(&s[..end].to_ascii_lowercase()) {
            let value = value.split(';').next().unwrap_or("");
            out[k] = Some(Some(strip(value).to_owned()));
        }
    }
    out.iter().any(Option::is_some).then_some(out)
}

/// Equivalente a _parse_int_loose. Err = caso raro que debe decidir Python.
fn parse_int(value: &Option<Option<String>>) -> Result<Option<i64>, ()> {
    let Some(Some(v)) = value else {
        return Ok(None);
    };
    let v = strip(v);
    if v.is_empty() {
        return Ok(None);
    }
    if !v.is_ascii() || v.contains('_') {
        return Err(());
    }
    let digits = v.strip_prefix(['+', '-']).unwrap_or(v);
    if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
        return v.parse().map(Some).map_err(|_| ());
    }
    match v.parse::<f64>() {
        Ok(f) if f.is_finite() && f.abs() < 9.0e15 => Ok(Some(f.trunc() as i64)),
        Ok(_) => Err(()),
        Err(_) => Ok(None),
    }
}

fn parse_bytes(raw: &[u8]) -> Option<Parsed> {
    let (text, encoding) = decode(raw)?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(&text);
    let (mut values, tolerant) = match parse_ini(text) {
        Some(v) => (v, false),
        None => (parse_tolerant(text)?, true),
    };
    let volume = parse_int(&values[1]).ok()?;
    let start = parse_int(&values[2]).ok()?;
    let end = parse_int(&values[3]).ok()?;
    // El parser tolerante solo da por bueno el bloque si leyo algun valor
    if tolerant && values[0].is_none() && (volume, start, end) == (None, None, None) {
        return None;
    }
    let crlf = raw.windows(2).any(|w| w == b"\r\n");
    Some((values[0].take().flatten(), volume, start, end, encoding, crlf))
}

fn parse_file(path: &Path) -> Option<Parsed> {
    catch_unwind(AssertUnwindSafe(|| {
        let raw = std::fs::read(path).ok()?;
        parse_bytes(&raw)
    }))
    .ok()
    .flatten()
}

/// Lee varios .def en paralelo. Un resultado por ruta, en el mismo orden;
/// None indica que ese archivo debe procesarlo scanner.py.
#[pyfunction]
fn scan_music(py: Python<'_>, paths: Vec<PathBuf>) -> Vec<Option<Parsed>> {
    py.detach(|| paths.par_iter().map(|p| parse_file(p)).collect())
}

#[pymodule]
fn bgm_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(scan_music, m)?)
}
