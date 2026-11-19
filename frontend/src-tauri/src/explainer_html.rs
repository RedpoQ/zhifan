//! Strict static allow-list for the generated explainer document.
//!
//! ## Why a validator instead of a keyword blacklist
//!
//! The document is written into the app cache and then handed to the **user's
//! real browser** as a `file://` page, where the desktop WebView CSP does not
//! apply. A "no `<script>`" blacklist is not a boundary: inline event handlers,
//! remote `<img>`/`<link>`, `<meta http-equiv=refresh>`, `<form>`, CSS `url()` /
//! `@import`, or a stray `<!--` all survive it. So this module accepts only the
//! exact static subset the frontend template can emit, and rejects everything
//! else:
//!
//! * tag names come from [`allowed_attributes`] (no `<script>`, `<iframe>`,
//!   `<object>`, `<embed>`, `<link>`, `<img>`, `<form>`, `<base>`, `<svg>`,
//!   `<template>`, `<video>`, `<a>` …);
//! * attribute names come from the same table, so `on*` handlers and
//!   `style="…url(…)"` cannot appear; values must be double/single quoted and
//!   are charset-bounded per attribute;
//! * `<meta>` is limited to `charset` / `name`+`content` (`http-equiv` — and
//!   therefore refresh — is not in the table);
//! * the `<style>` block is plain CSS from a closed set: no `url(`, `@import`,
//!   `expression(`, `javascript:`, backslash escapes or `<`;
//! * text and attribute values may only use the five entities
//!   `escapeHtml` produces (`&amp; &lt; &gt; &quot; &#39;`), so an unescaped
//!   `&…;` (or a raw `<`) fails instead of being passed through;
//! * comments and processing instructions are rejected.
//!
//! ## What this is not
//!
//! It is not an HTML sanitizer and not a second template: it never rewrites or
//! repairs a document. The frontend template stays the only generator; this
//! guard only proves the output is inside the agreed shape, and **fails closed**
//! (the drawer sees `EXPLAINER_HTML_NOT_GENERATED`) when the two drift. Widening
//! the tables below is therefore a deliberate two-sided change.

/// Where the document left the allowed shape. Carried for tests and for
/// diagnostics by the caller; never rendered to the user.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct HtmlViolation {
    pub(crate) rule: &'static str,
}

impl HtmlViolation {
    const fn new(rule: &'static str) -> Self {
        Self { rule }
    }
}

const ENTITIES: [&str; 5] = ["&amp;", "&lt;", "&gt;", "&quot;", "&#39;"];

/// Attribute sets. Kept as separate constants so the only place a tag name may
/// appear is [`allowed_attributes`], and the only place an attribute name may
/// appear is here — a new tag or attribute is therefore a visible, two-sided
/// change rather than an incidental edit.
const NO_ATTRIBUTES: &[&str] = &[];
const TEXT_ATTRIBUTES: &[&str] = &[
    "class",
    "id",
    "role",
    "aria-label",
    "aria-hidden",
    "aria-describedby",
];
const DOCUMENT_ATTRIBUTES: &[&str] = &["lang"];
const META_ATTRIBUTES: &[&str] = &["charset", "name", "content"];
const CELL_ATTRIBUTES: &[&str] = &[
    "class",
    "id",
    "role",
    "colspan",
    "rowspan",
    "scope",
    "aria-label",
    "aria-hidden",
];

/// Tags the template may use, mapped to the only attributes each may carry.
///
/// `None` means "tag not allowed at all". Names are matched case-insensitively,
/// so an uppercase spelling cannot slip past the table.
fn allowed_attributes(tag: &str) -> Option<&'static [&'static str]> {
    let attributes: &'static [&'static str] = match tag {
        "html" => DOCUMENT_ATTRIBUTES,
        "head" => NO_ATTRIBUTES,
        "title" => NO_ATTRIBUTES,
        "style" => NO_ATTRIBUTES,
        "meta" => META_ATTRIBUTES,
        "body" | "main" | "header" | "footer" | "nav" | "section" | "article" | "aside" | "div"
        | "span" | "p" | "blockquote" | "pre" | "code" | "strong" | "em" | "b" | "i" | "u" | "s"
        | "small" | "sub" | "sup" | "mark" | "h1" | "h2" | "h3" | "h4" | "h5" | "h6" | "ul" | "ol"
        | "li" | "dl" | "dt" | "dd" | "table" | "thead" | "tbody" | "tfoot" | "tr" | "figure"
        | "figcaption" | "caption" => TEXT_ATTRIBUTES,
        // Disclosure widget for the collapsed reference solution. `open` is not in
        // the attribute table, so the guard only ever accepts the *collapsed*
        // shape the template emits.
        "details" | "summary" => TEXT_ATTRIBUTES,
        "br" | "hr" => NO_ATTRIBUTES,
        "td" | "th" => CELL_ATTRIBUTES,
        _ => return None,
    };
    Some(attributes)
}

/// Elements that must not have a closing tag in the template.
fn is_void(tag: &str) -> bool {
    matches!(tag, "meta" | "br" | "hr")
}

/// Validate one generated document against the static subset.
pub(crate) fn validate(html: &str) -> Result<(), HtmlViolation> {
    let bytes = html.as_bytes();
    let mut index = skip_ascii_whitespace(bytes, 0);

    const DOCTYPE: &[u8] = b"<!doctype html";
    if !starts_with_ignore_ascii_case(&bytes[index..], DOCTYPE) {
        return Err(HtmlViolation::new("doctype"));
    }
    index = expect_tag_end(bytes, index + DOCTYPE.len())?;

    let mut saw_html = false;
    let mut saw_head = false;
    let mut saw_body = false;

    while index < bytes.len() {
        let Some(offset) = bytes[index..].iter().position(|byte| *byte == b'<') else {
            validate_text(&html[index..])?;
            break;
        };
        if offset > 0 {
            validate_text(&html[index..index + offset])?;
            index += offset;
        }

        let rest = &bytes[index..];
        if rest.starts_with(b"<!--") {
            return Err(HtmlViolation::new("comment"));
        }
        if rest.starts_with(b"<?") || rest.starts_with(b"<!") {
            return Err(HtmlViolation::new("processing_instruction"));
        }

        let closing = rest.get(1) == Some(&b'/');
        let name_start = index + if closing { 2 } else { 1 };
        let mut name_end = name_start;
        while name_end < bytes.len() && bytes[name_end].is_ascii_alphanumeric() {
            name_end += 1;
        }
        if name_end == name_start {
            return Err(HtmlViolation::new("tag_name"));
        }
        let tag = html[name_start..name_end].to_ascii_lowercase();
        let Some(attributes) = allowed_attributes(&tag) else {
            return Err(HtmlViolation::new("tag"));
        };
        if tag == "html" {
            saw_html = true;
        }
        if tag == "head" {
            saw_head = true;
        }
        if tag == "body" {
            saw_body = true;
        }

        index = name_end;
        if closing {
            if is_void(&tag) {
                return Err(HtmlViolation::new("void_close"));
            }
            index = skip_ascii_whitespace(bytes, index);
            if bytes.get(index) != Some(&b'>') {
                return Err(HtmlViolation::new("close_tag_shape"));
            }
            index += 1;
            continue;
        }

        loop {
            index = skip_ascii_whitespace(bytes, index);
            match bytes.get(index) {
                Some(b'>') => {
                    index += 1;
                    break;
                }
                Some(b'/') if bytes.get(index + 1) == Some(&b'>') => {
                    if !is_void(&tag) {
                        return Err(HtmlViolation::new("self_closing"));
                    }
                    index += 2;
                    break;
                }
                Some(_) => {}
                None => return Err(HtmlViolation::new("unterminated_tag")),
            }

            let attr_start = index;
            while index < bytes.len()
                && (bytes[index].is_ascii_alphanumeric() || matches!(bytes[index], b'-' | b'_' | b':'))
            {
                index += 1;
            }
            if index == attr_start {
                return Err(HtmlViolation::new("attribute_name"));
            }
            let attribute = html[attr_start..index].to_ascii_lowercase();
            if !attributes.contains(&attribute.as_str()) {
                return Err(HtmlViolation::new("attribute"));
            }

            index = skip_ascii_whitespace(bytes, index);
            if bytes.get(index) != Some(&b'=') {
                return Err(HtmlViolation::new("attribute_value"));
            }
            index = skip_ascii_whitespace(bytes, index + 1);

            let quote = match bytes.get(index) {
                Some(b'"') => b'"',
                Some(b'\'') => b'\'',
                _ => return Err(HtmlViolation::new("attribute_unquoted")),
            };
            index += 1;
            let value_start = index;
            while index < bytes.len() && bytes[index] != quote {
                index += 1;
            }
            if index >= bytes.len() {
                return Err(HtmlViolation::new("attribute_unterminated"));
            }
            let value = &html[value_start..index];
            index += 1;

            validate_attribute_value(&tag, &attribute, value)?;
        }

        // `<style>` is a raw-text element: the block runs to `</style>` and is
        // checked as CSS regardless of how the start tag was spaced.
        if tag == "style" {
            let close = find_close_style(bytes, index)?;
            validate_css(&html[index..close])?;
            index = close;
        }
    }

    if !saw_html || !saw_head || !saw_body {
        return Err(HtmlViolation::new("document_shape"));
    }
    Ok(())
}

fn expect_tag_end(bytes: &[u8], index: usize) -> Result<usize, HtmlViolation> {
    let index = skip_ascii_whitespace(bytes, index);
    if bytes.get(index) != Some(&b'>') {
        return Err(HtmlViolation::new("doctype_shape"));
    }
    Ok(index + 1)
}

fn find_close_style(bytes: &[u8], from: usize) -> Result<usize, HtmlViolation> {
    const CLOSE: &[u8] = b"</style";
    let mut index = from;
    while index < bytes.len() {
        if starts_with_ignore_ascii_case(&bytes[index..], CLOSE) {
            return Ok(index);
        }
        index += 1;
    }
    Err(HtmlViolation::new("style_unterminated"))
}

fn validate_text(text: &str) -> Result<(), HtmlViolation> {
    let mut rest = text;
    while let Some(position) = rest.find('&') {
        let tail = &rest[position..];
        match ENTITIES
            .iter()
            .find(|entity| tail.starts_with(**entity))
        {
            Some(entity) => rest = &tail[entity.len()..],
            None => return Err(HtmlViolation::new("entity")),
        }
    }
    if text.contains('\u{0}') {
        return Err(HtmlViolation::new("nul"));
    }
    Ok(())
}

fn validate_attribute_value(
    tag: &str,
    attribute: &str,
    value: &str,
) -> Result<(), HtmlViolation> {
    if value.contains(['<', '>', '\\', '\u{0}']) {
        return Err(HtmlViolation::new("attribute_charset"));
    }
    validate_text(value)?;

    match (tag, attribute) {
        ("html", "lang") | ("td", "scope") | ("th", "scope") => {
            if !value.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-') {
                return Err(HtmlViolation::new("attribute_charset"));
            }
        }
        (_, "class") | (_, "id") => {
            if !value.bytes().all(|byte| {
                byte.is_ascii_alphanumeric()
                    || matches!(byte, b' ' | b'-' | b'_' | b':' | b'.' | b'/')
            }) {
                return Err(HtmlViolation::new("class_charset"));
            }
        }
        ("td", "colspan") | ("td", "rowspan") | ("th", "colspan") | ("th", "rowspan") => {
            if value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_digit()) {
                return Err(HtmlViolation::new("span_charset"));
            }
        }
        (_, "aria-hidden") => {
            if value != "true" && value != "false" {
                return Err(HtmlViolation::new("aria_hidden_charset"));
            }
        }
        ("meta", "charset") => {
            if !value.eq_ignore_ascii_case("utf-8") {
                return Err(HtmlViolation::new("meta_charset"));
            }
        }
        ("meta", "name") => {
            if value != "viewport" && value != "description" {
                return Err(HtmlViolation::new("meta_name"));
            }
        }
        ("meta", "content") => {
            if !value.bytes().all(|byte| {
                byte.is_ascii_alphanumeric()
                    || matches!(byte, b' ' | b',' | b'.' | b'=' | b'-' | b'_' | b'(' | b')')
            }) {
                return Err(HtmlViolation::new("meta_content"));
            }
        }
        (_, "role") | (_, "aria-label") | (_, "aria-describedby") => {
            if !value.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() || matches!(byte, b' ' | b'-' | b'_' | b':' | b'.')
            }) {
                return Err(HtmlViolation::new("aria_charset"));
            }
        }
        _ => return Err(HtmlViolation::new("attribute")),
    }
    Ok(())
}

/// The `<style>` block is layout only: no fetch, no import, no escape hatch.
///
/// `image-set(` and `src:` are listed next to `url(` because they are simply other
/// ways for CSS to name a resource; the injected CSP meta is the boundary that
/// actually stops the request, this table just keeps the shape small.
fn validate_css(css: &str) -> Result<(), HtmlViolation> {
    // A backslash can smuggle a CSS escape such as `\75 rl(` past a keyword
    // scan, so escapes are out entirely; `<` is what would end the element.
    if css.contains('\\') {
        return Err(HtmlViolation::new("css_escape"));
    }
    if css.contains('<') {
        return Err(HtmlViolation::new("css_markup"));
    }
    for banned in [
        "url(",
        "image-set(",
        "src:",
        "@import",
        "expression(",
        "javascript:",
        "-moz-binding",
        "behavior:",
    ] {
        if contains_ignore_ascii_case(css.as_bytes(), banned.as_bytes()) {
            return Err(HtmlViolation::new("css_active_content"));
        }
    }
    Ok(())
}

fn skip_ascii_whitespace(bytes: &[u8], mut index: usize) -> usize {
    while index < bytes.len() && bytes[index].is_ascii_whitespace() {
        index += 1;
    }
    index
}

pub(crate) fn starts_with_ignore_ascii_case(haystack: &[u8], needle: &[u8]) -> bool {
    haystack.len() >= needle.len() && haystack[..needle.len()].eq_ignore_ascii_case(needle)
}

fn find_ignore_ascii_case(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || haystack.len() < needle.len() {
        return None;
    }
    haystack
        .windows(needle.len())
        .position(|window| window.eq_ignore_ascii_case(needle))
}

pub(crate) fn contains_ignore_ascii_case(haystack: &[u8], needle: &[u8]) -> bool {
    find_ignore_ascii_case(haystack, needle).is_some()
}

/// Offset of the first `<head ...>` start tag in `html` (case-insensitive), or
/// `None` when the document has no head element.
pub(crate) fn head_open_end(html: &str) -> Option<usize> {
    let bytes = html.as_bytes();
    let mut from = 0usize;
    while let Some(offset) = find_ignore_ascii_case(&bytes[from..], b"<head") {
        let start = from + offset;
        let after = start + b"<head".len();
        // `<header>` starts with `<head`; only a real head element ends here.
        let boundary = bytes.get(after).copied();
        if matches!(
            boundary,
            Some(b'>') | Some(b' ') | Some(b'\t') | Some(b'\r') | Some(b'\n') | Some(b'/')
        ) {
            let mut index = after;
            while index < bytes.len() && bytes[index] != b'>' {
                index += 1;
            }
            return (index < bytes.len()).then_some(index + 1);
        }
        from = after;
    }
    None
}
