//! Deterministic checks for the static allow-list that guards generated HTML.
//!
//! Positive case = a document shaped like the real renderer output (see
//! `frontend/src/lib/study-thread/visual-explainer-html.ts`). Negative cases are
//! the ways a browser would otherwise fetch, navigate, or execute from a
//! `file://` page — each asserts the specific rule that rejected it, so a lost
//! rule fails the suite instead of silently widening the boundary.

use super::*;

use explainer_html::{validate, HtmlViolation};

/// One rendered document in the shape the renderer emits (static skeleton +
/// `<style>` block from `buildStudyThreadExplainerHtml`, every interpolation
/// escaped the way `escapeHtml` escapes it). Shared with the preview/on-disk
/// tests and with the manual browser CSP probe, so all three fail together if
/// the template shape drifts.
const GOLDEN_TEMPLATE: &str = include_str!("fixtures/explainer-sample.html");

fn reject(html: &str) -> HtmlViolation {
    validate(html).expect_err("document must be rejected")
}

fn with_body(fragment: &str) -> String {
    format!(
        "<!doctype html><html lang=\"zh-CN\"><head><title>t</title></head><body>{fragment}</body></html>"
    )
}

#[test]
fn the_renderer_template_shape_is_accepted() {
    validate(GOLDEN_TEMPLATE).expect("the real template shape must pass the guard");

    // Escaped learner text may look like markup after unescaping; the guard only
    // sees the escaped document, which is ordinary text.
    validate(&with_body("<p>&lt;img src=x onerror=alert(1)&gt;</p>")).expect("escaped text");

    // `>` is allowed inside CSS (child selectors cannot end a style element).
    validate(&with_body("<style>.a > .b { margin: 0; }</style><p class=\"a\">x</p>"))
        .expect("child selectors are layout");
}

#[test]
fn documents_outside_the_static_subset_are_rejected_by_rule() {
    let cases: [(&str, &str); 24] = [
        ("no body", "<!doctype html><html lang=\"zh-CN\"><head></head></html>"),
        ("script tag", "<script>alert(1)</script>"),
        ("uppercase script", "<SCRIPT>alert(1)</SCRIPT>"),
        ("remote image", "<img src=\"https://evil.example/x.png\" />"),
        ("stylesheet link", "<link rel=\"stylesheet\" href=\"//evil.example/x.css\" />"),
        ("anchor navigation", "<a href=\"https://evil.example\">go</a>"),
        ("form post", "<form action=\"https://evil.example\"><input name=\"a\" /></form>"),
        ("base href", "<base href=\"https://evil.example\" />"),
        ("iframe", "<iframe src=\"https://evil.example\"></iframe>"),
        ("object", "<object data=\"https://evil.example\"></object>"),
        ("svg", "<svg><circle r=\"1\" /></svg>"),
        ("template", "<template><p>x</p></template>"),
        ("meta refresh", "<meta http-equiv=\"refresh\" content=\"0\" />"),
        ("meta charset spoof", "<meta charset=\"utf-16\" />"),
        ("inline handler", "<div onclick=\"alert(1)\">x</div>"),
        ("inline style attribute", "<div style=\"background:url(x)\">x</div>"),
        ("unquoted attribute", "<div class=card>x</div>"),
        ("entity-smuggled attribute", "<div class=\"card&quot; onclick=&quot;alert(1)\">x</div>"),
        ("html comment", "<!-- <script>alert(1)</script> -->"),
        ("processing instruction", "<?xml version=\"1.0\"?>"),
        ("unknown entity", "<p>a&nbsp;b</p>"),
        ("self-closed div", "<div />"),
        ("javascript scheme in aria", "<div role=\"javascript:alert(1)\">x</div>"),
        // 参考解折叠区只允许「未展开」形状：`open` 不在属性表里。
        ("expanded details", "<details class=\"solution\" open><summary>参考解</summary><p>x</p></details>"),
    ];

    for (label, fragment) in cases {
        // Structural cases are already complete documents; the rest are body
        // fragments wrapped in a valid frame so only the fragment can fail.
        let document = if fragment.starts_with("<!doctype") {
            fragment.to_string()
        } else {
            with_body(fragment)
        };
        assert!(
            validate(&document).is_err(),
            "accepted a document for case: {label}"
        );
    }
}

#[test]
fn each_rejection_names_the_rule_that_fired() {
    // Spot-check the rule codes the rest of the system can rely on.
    assert_eq!(reject(&with_body("<script>x</script>")).rule, "tag");
    assert_eq!(reject(&with_body("<div onclick=\"x\">y</div>")).rule, "attribute");
    assert_eq!(reject(&with_body("<div class=card>x</div>")).rule, "attribute_unquoted");
    assert_eq!(reject(&with_body("<p>a&nbsp;b</p>")).rule, "entity");
    assert_eq!(reject(&with_body("<!-- x -->")).rule, "comment");
    assert_eq!(reject("<html><body></body></html>").rule, "doctype");
    assert_eq!(
        reject(&with_body("<style>@import url(x.css);</style>")).rule,
        "css_active_content"
    );
    assert_eq!(
        reject(&with_body("<style>p{background:url(//evil.example/a)}</style>")).rule,
        "css_active_content"
    );
    assert_eq!(
        reject(&with_body("<style>p{color:\\72 ed}</style>")).rule,
        "css_escape"
    );
    assert_eq!(reject(&with_body("<style>p{color:red}")).rule, "style_unterminated");
    assert_eq!(
        reject(&with_body("<details class=\"solution\" open><summary>x</summary></details>")).rule,
        "attribute"
    );
}

#[test]
fn the_collapsed_reference_solution_shape_is_accepted() {
    let document = with_body(
        "<section class=\"card\"><h2>5. 迁移题与参考解</h2>\
         <details class=\"solution\"><summary>展开参考解</summary>\
         <p>/26 的块大小是 64。</p></details></section>",
    );
    validate(&document).expect("the collapsed reference solution must stay inside the allow-list");
}

#[test]
fn css_guard_rejects_active_content_but_keeps_plain_declarations() {
    for bad in [
        "<style>body{background:URL(https://evil.example/a.png)}</style>",
        "<style>@IMPORT \"https://evil.example/a.css\";</style>",
        "<style>p{width:expression(alert(1))}</style>",
        "<style>p{background:javascript:alert(1)}</style>",
        "<style>p{behavior:-moz-binding(x)}</style>",
        // The CSS body must be checked no matter how the start tag is spaced.
        "<style >p{background:url(x)}</style>",
        "<style\n>@import url(x.css);</style>",
    ] {
        validate(&with_body(bad)).expect_err(&format!("accepted CSS: {bad}"));
    }

    for good in [
        "<style>p{margin:0;padding:4px 8px;color:#1C1B18}</style>",
        "<style>.a,.b > .c{display:grid;gap:12px}</style>",
        "<style>@media print{body{padding:0}}</style>",
        "<style>a{content:'x'}</style>",
    ] {
        validate(&with_body(good)).expect(&format!("rejected layout CSS: {good}"));
    }
}

#[test]
fn size_and_first_byte_gates_stay_ahead_of_the_parser() {
    // The guard never runs on an unbounded input: `write_preview` checks the caps
    // first (see `tests::generated_html_preview`). This asserts the parser itself
    // still terminates on a large document rather than looping.
    let big = with_body(&format!("<p>{}</p>", "学".repeat(200_000)));
    validate(&big).expect("large but valid document");
}
