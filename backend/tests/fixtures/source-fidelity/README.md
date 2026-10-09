# Frozen Phase 2 synthetic source fixtures

These three inputs and expected.json files are byte-identical copies of the
approved Phase 2-B Round 2 SYNTHETIC_REGRESSION evidence. SHA256.json freezes both
inputs and expectations; tests verify these identities. No real user materials,
credentials or machine paths are included. DOCX files are fixed test assets, not
runtime output. The samples do not establish real-world four-format acceptance.

- SR-ZF-B01-DOCX-001: H1/H2, repeated titles under different parents, table facts,
  empty paragraphs and logical body positions.
- SR-ZF-B02-DOCX-001: literal code paragraphs, 0/4/8-space indentation, long line,
  identifiers and neighboring themes.
- SR-ZF-B02-MD-001: the same code/facts with source lines and fenced Markdown.

Learning text may omit Markdown formatting and use derived DOCX table separators;
original bytes and verified source spans remain evidence. Expectations were not
relaxed to make the new parser pass. Additional temporary cases exercise tabs,
line endings, oversized atoms, unsupported structure and revision/history safety.
