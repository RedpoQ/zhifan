package preview

import "strings"

// This file is the static allow-list for the generated explainer document.
//
// ## Why a validator instead of a keyword blacklist
//
// The document is written into the app cache and then handed to the user's real
// browser as a `file://` page, where the desktop web view's CSP does not apply. A
// "no `<script>`" blacklist is not a boundary: inline event handlers, a remote
// `<img>`/`<link>`, `<meta http-equiv=refresh>`, `<form>`, CSS `url()` /
// `@import`, or a stray `<!--` all survive it. So this validator accepts only the
// exact static subset the frontend template can emit, and rejects everything else:
//
//   - tag names come from [allowedAttributes] (no `<script>`, `<iframe>`,
//     `<object>`, `<embed>`, `<link>`, `<img>`, `<form>`, `<base>`, `<svg>`,
//     `<template>`, `<video>`, `<a>` …);
//   - attribute names come from the same table, so `on*` handlers and
//     `style="…url(…)"` cannot appear; values must be quoted and are
//     charset-bounded per attribute;
//   - `<meta>` is limited to `charset` / `name` + `content` (`http-equiv` — and
//     therefore refresh — is not in the table);
//   - the `<style>` block is plain CSS from a closed set: no `url(`, `@import`,
//     `expression(`, `javascript:` or backslash escapes;
//   - text and attribute values may only use the five entities `escapeHtml`
//     produces (`&amp; &lt; &gt; &quot; &#39;`), so an unescaped `&…;` (or a raw
//     `<`) fails instead of being passed through;
//   - comments and processing instructions are rejected.
//
// ## What this is not
//
// It is not an HTML sanitizer and not a second template: it never rewrites or
// repairs a document. The frontend template stays the only generator; this guard
// only proves the output is inside the agreed shape, and **fails closed** (the
// drawer sees `EXPLAINER_HTML_NOT_GENERATED`) when the two drift. Widening the
// tables below is therefore a deliberate two-sided change, and
// `validate_test.go` pins each rule.
//
// Ported from `frontend/src-tauri/src/explainer_html.rs`
// (`docs/MYGO_HOST_CONTRACT.md` §3.5 E3 allows a different implementation of the
// same rule set; the assertions are the spec).

// Violation names where a document left the allowed shape. It is carried for
// tests and for a caller's own diagnostics; it is never shown to a user.
type Violation struct {
	// Rule is the stable name of the check that failed.
	Rule string
}

// entities are the only ones `escapeHtml` emits.
var entities = []string{"&amp;", "&lt;", "&gt;", "&quot;", "&#39;"}

// Attribute sets. Kept as separate values so the only place a tag name may appear
// is [allowedAttributes], and the only place an attribute name may appear is
// here: a new tag or attribute is therefore a visible, two-sided change rather
// than an incidental edit.
var (
	noAttributes       = []string{}
	textAttributes     = []string{"class", "id", "role", "aria-label", "aria-hidden", "aria-describedby"}
	documentAttributes = []string{"lang"}
	metaAttributes     = []string{"charset", "name", "content"}
	cellAttributes     = []string{"class", "id", "role", "colspan", "rowspan", "scope", "aria-label", "aria-hidden"}
)

// textTags share [textAttributes].
var textTags = []string{
	"body", "main", "header", "footer", "nav", "section", "article", "aside", "div",
	"span", "p", "blockquote", "pre", "code", "strong", "em", "b", "i", "u", "s",
	"small", "sub", "sup", "mark", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol",
	"li", "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "figure",
	"figcaption", "caption",
	// Disclosure widget for the collapsed reference solution. `open` is not in the
	// attribute table, so the guard only ever accepts the *collapsed* shape the
	// template emits.
	"details", "summary",
}

// allowedAttributes is the tag table: the only attributes each tag may carry.
//
// `nil, false` means "tag not allowed at all". Names are matched
// case-insensitively, so an uppercase spelling cannot slip past the table.
func allowedAttributes(tag string) ([]string, bool) {
	switch tag {
	case "html":
		return documentAttributes, true
	case "head", "title", "style":
		return noAttributes, true
	case "meta":
		return metaAttributes, true
	case "br", "hr":
		return noAttributes, true
	case "td", "th":
		return cellAttributes, true
	}
	if contains(textTags, tag) {
		return textAttributes, true
	}
	return nil, false
}

// void reports whether an element must not have a closing tag.
func void(tag string) bool { return tag == "meta" || tag == "br" || tag == "hr" }

// validate checks one generated document against the static subset.
func validate(html string) *Violation {
	b := []byte(html)
	index := skipSpace(b, 0)

	const doctype = "<!doctype html"
	if !startsWithFold(b[index:], doctype) {
		return violation("doctype")
	}
	next, bad := expectTagEnd(b, index+len(doctype))
	if bad != nil {
		return bad
	}
	index = next

	var sawHTML, sawHead, sawBody bool

	for index < len(b) {
		offset := indexBytes(b, index, '<')
		if offset < 0 {
			if bad := validateText(html[index:]); bad != nil {
				return bad
			}
			break
		}
		if offset > 0 {
			if bad := validateText(html[index : index+offset]); bad != nil {
				return bad
			}
			index += offset
		}

		rest := b[index:]
		if startsWith(rest, "<!--") {
			return violation("comment")
		}
		if startsWith(rest, "<?") || startsWith(rest, "<!") {
			return violation("processing_instruction")
		}

		closing := len(rest) > 1 && rest[1] == '/'
		nameStart := index + 1
		if closing {
			nameStart = index + 2
		}
		nameEnd := nameStart
		for nameEnd < len(b) && isAlnum(b[nameEnd]) {
			nameEnd++
		}
		if nameEnd == nameStart {
			return violation("tag_name")
		}
		tag := asciiLower(html[nameStart:nameEnd])
		attributes, ok := allowedAttributes(tag)
		if !ok {
			return violation("tag")
		}
		switch tag {
		case "html":
			sawHTML = true
		case "head":
			sawHead = true
		case "body":
			sawBody = true
		}

		index = nameEnd
		if closing {
			if void(tag) {
				return violation("void_close")
			}
			index = skipSpace(b, index)
			if index >= len(b) || b[index] != '>' {
				return violation("close_tag_shape")
			}
			index++
			continue
		}

		for {
			index = skipSpace(b, index)
			if index >= len(b) {
				return violation("unterminated_tag")
			}
			if b[index] == '>' {
				index++
				break
			}
			if b[index] == '/' && index+1 < len(b) && b[index+1] == '>' {
				if !void(tag) {
					return violation("self_closing")
				}
				index += 2
				break
			}

			attrStart := index
			for index < len(b) && (isAlnum(b[index]) || b[index] == '-' || b[index] == '_' || b[index] == ':') {
				index++
			}
			if index == attrStart {
				return violation("attribute_name")
			}
			attribute := asciiLower(html[attrStart:index])
			if !contains(attributes, attribute) {
				return violation("attribute")
			}

			index = skipSpace(b, index)
			if index >= len(b) || b[index] != '=' {
				return violation("attribute_value")
			}
			index = skipSpace(b, index+1)

			if index >= len(b) || (b[index] != '"' && b[index] != '\'') {
				return violation("attribute_unquoted")
			}
			quote := b[index]
			index++
			valueStart := index
			for index < len(b) && b[index] != quote {
				index++
			}
			if index >= len(b) {
				return violation("attribute_unterminated")
			}
			value := html[valueStart:index]
			index++

			if bad := validateAttributeValue(tag, attribute, value); bad != nil {
				return bad
			}
		}

		// `<style>` is a raw-text element: the block runs to `</style>` and is
		// checked as CSS regardless of how the start tag was spaced.
		if tag == "style" {
			close, bad := findCloseStyle(b, index)
			if bad != nil {
				return bad
			}
			if bad := validateCSS(html[index:close]); bad != nil {
				return bad
			}
			index = close
		}
	}

	if !sawHTML || !sawHead || !sawBody {
		return violation("document_shape")
	}
	return nil
}

func expectTagEnd(b []byte, index int) (int, *Violation) {
	index = skipSpace(b, index)
	if index >= len(b) || b[index] != '>' {
		return 0, violation("doctype_shape")
	}
	return index + 1, nil
}

func findCloseStyle(b []byte, from int) (int, *Violation) {
	const close = "</style"
	for index := from; index < len(b); index++ {
		if startsWithFold(b[index:], close) {
			return index, nil
		}
	}
	return 0, violation("style_unterminated")
}

func validateText(text string) *Violation {
	rest := text
	for {
		position := strings.IndexByte(rest, '&')
		if position < 0 {
			break
		}
		tail := rest[position:]
		matched := ""
		for _, entity := range entities {
			if strings.HasPrefix(tail, entity) {
				matched = entity
				break
			}
		}
		if matched == "" {
			return violation("entity")
		}
		rest = tail[len(matched):]
	}
	if strings.IndexByte(text, 0) >= 0 {
		return violation("nul")
	}
	return nil
}

func validateAttributeValue(tag, attribute, value string) *Violation {
	if strings.ContainsAny(value, "<>\\\x00") {
		return violation("attribute_charset")
	}
	if bad := validateText(value); bad != nil {
		return bad
	}

	switch {
	case tag == "html" && attribute == "lang", attribute == "scope":
		if !allBytes(value, func(c byte) bool { return isAlnum(c) || c == '-' }) {
			return violation("attribute_charset")
		}
	case attribute == "class", attribute == "id":
		if !allBytes(value, func(c byte) bool {
			return isAlnum(c) || c == ' ' || c == '-' || c == '_' || c == ':' || c == '.' || c == '/'
		}) {
			return violation("class_charset")
		}
	case attribute == "colspan", attribute == "rowspan":
		if value == "" || !allBytes(value, isDigit) {
			return violation("span_charset")
		}
	case attribute == "aria-hidden":
		if value != "true" && value != "false" {
			return violation("aria_hidden_charset")
		}
	case tag == "meta" && attribute == "charset":
		if !strings.EqualFold(value, "utf-8") {
			return violation("meta_charset")
		}
	case tag == "meta" && attribute == "name":
		if value != "viewport" && value != "description" {
			return violation("meta_name")
		}
	case tag == "meta" && attribute == "content":
		if !allBytes(value, func(c byte) bool {
			return isAlnum(c) || c == ' ' || c == ',' || c == '.' || c == '=' ||
				c == '-' || c == '_' || c == '(' || c == ')'
		}) {
			return violation("meta_content")
		}
	case attribute == "role", attribute == "aria-label", attribute == "aria-describedby":
		if !allBytes(value, func(c byte) bool {
			return isAlnum(c) || c == ' ' || c == '-' || c == '_' || c == ':' || c == '.'
		}) {
			return violation("aria_charset")
		}
	default:
		return violation("attribute")
	}
	return nil
}

// validateCSS keeps the `<style>` block layout-only: no fetch, no import, no
// escape hatch.
//
// `image-set(` and `src:` are listed next to `url(` because they are other ways
// for CSS to name a resource; the injected CSP is the boundary that actually
// stops the request, this table just keeps the shape small.
func validateCSS(css string) *Violation {
	// A backslash can smuggle a CSS escape such as `\75 rl(` past a keyword scan,
	// so escapes are out entirely; `<` is what would end the element.
	if strings.ContainsRune(css, '\\') {
		return violation("css_escape")
	}
	if strings.ContainsRune(css, '<') {
		return violation("css_markup")
	}
	banned := []string{
		"url(", "image-set(", "src:", "@import", "expression(", "javascript:",
		"-moz-binding", "behavior:",
	}
	for _, needle := range banned {
		if containsFold(css, needle) {
			return violation("css_active_content")
		}
	}
	return nil
}

// headOpenEnd is the offset just past the first `<head …>` start tag, or 0 and
// false when the document has no head element.
//
// The CSP meta the shell injects goes there, so a document without a head has
// nowhere to carry the policy and is refused rather than written unprotected.
func headOpenEnd(html string) (int, bool) {
	b := []byte(html)
	for from := 0; ; {
		offset := indexFold(b[from:], "<head")
		if offset < 0 {
			return 0, false
		}
		start := from + offset
		after := start + len("<head")
		// `<header>` starts with `<head`; only a real head element ends here.
		boundary := byte(0)
		if after < len(b) {
			boundary = b[after]
		}
		if boundary == '>' || boundary == ' ' || boundary == '\t' || boundary == '\r' ||
			boundary == '\n' || boundary == '/' {
			index := after
			for index < len(b) && b[index] != '>' {
				index++
			}
			if index < len(b) {
				return index + 1, true
			}
			return 0, false
		}
		from = after
	}
}

// ---------------------------------------------------------------------------
// Small byte helpers, spelled here so the parser is not mistaken for something
// that understands Unicode tag names.
// ---------------------------------------------------------------------------

func violation(rule string) *Violation { return &Violation{Rule: rule} }

func skipSpace(b []byte, index int) int {
	for index < len(b) {
		switch b[index] {
		case ' ', '\t', '\n', '\r', '\f', '\v':
			index++
		default:
			return index
		}
	}
	return index
}

func indexBytes(b []byte, from int, want byte) int {
	for i := from; i < len(b); i++ {
		if b[i] == want {
			return i - from
		}
	}
	return -1
}

func isAlnum(c byte) bool {
	return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9'
}

func isDigit(c byte) bool { return c >= '0' && c <= '9' }

func allBytes(value string, ok func(byte) bool) bool {
	for i := 0; i < len(value); i++ {
		if !ok(value[i]) {
			return false
		}
	}
	return true
}

func asciiLower(s string) string {
	b := []byte(s)
	for i := range b {
		if b[i] >= 'A' && b[i] <= 'Z' {
			b[i] += 'a' - 'A'
		}
	}
	return string(b)
}

func startsWith(b []byte, prefix string) bool {
	return len(b) >= len(prefix) && string(b[:len(prefix)]) == prefix
}

func startsWithFold(b []byte, prefix string) bool {
	if len(b) < len(prefix) {
		return false
	}
	for i := 0; i < len(prefix); i++ {
		if !foldEqual(b[i], prefix[i]) {
			return false
		}
	}
	return true
}

// indexFold finds needle in b, comparing ASCII case-insensitively.
//
// It compares byte by byte instead of lowercasing the haystack: the style block
// of a 4 MiB document is scanned once per `</style` candidate, and a copy per
// candidate would be quadratic.
func indexFold(b []byte, needle string) int {
	n := len(needle)
	if n == 0 || len(b) < n {
		return -1
	}
	for i := 0; i+n <= len(b); i++ {
		if !foldEqual(b[i], needle[0]) {
			continue
		}
		match := true
		for j := 1; j < n; j++ {
			if !foldEqual(b[i+j], needle[j]) {
				match = false
				break
			}
		}
		if match {
			return i
		}
	}
	return -1
}

func foldEqual(a, b byte) bool {
	if a >= 'A' && a <= 'Z' {
		a += 'a' - 'A'
	}
	if b >= 'A' && b <= 'Z' {
		b += 'a' - 'A'
	}
	return a == b
}

func containsFold(s, needle string) bool { return indexFold([]byte(s), needle) >= 0 }

func contains(list []string, want string) bool {
	for _, item := range list {
		if item == want {
			return true
		}
	}
	return false
}
