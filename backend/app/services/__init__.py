"""Application service exports."""

from app.models.question_types import normalize_question_type, question_type_label

from .answer_service import AnswerResult, submit_answer
from .document_ingestion import IngestedDocument, ingest_parsed_document
from .document_parsers import (
    ParsedDocument,
    ParsedPage,
    ParseError,
    get_parser,
    parse_docx,
    parse_markdown,
    parse_pptx,
)
from .document_processor import (
    DocumentProcessResult,
    process_document,
    process_pdf_document,
)
from .learning_unit_service import (
    GeneratedLearningUnit,
    generate_learning_units_for_document,
    save_learning_units,
)
from .llm_client import (
    DeepSeekClient,
    LLMClient,
    LLMClientError,
    LLMConfigurationError,
    LLMRequestError,
    LLMResponseError,
    NotConfiguredLLMClient,
)
from .local_retrieval import ChunkSearchResult, search_chunks
from .pdf_parser import ParsedPdfDocument, ParsedPdfPage, PdfParserError, parse_pdf
from .question_answering import Citation, DocumentAnswer, ask_document_question
from .question_llm_service import (
    LLMContextChunk,
    LLMQuestionCandidate,
    QuestionLLMResult,
    generate_question_candidates_with_llm,
)
from .question_service import (
    GeneratedQuestion,
    generate_questions_for_learning_unit,
    generate_questions_for_learning_unit_result,
    save_questions,
)
from .text_chunker import TextChunk, chunk_pages

__all__ = [
    "AnswerResult",
    "ChunkSearchResult",
    "Citation",
    "DeepSeekClient",
    "DocumentAnswer",
    "DocumentProcessResult",
    "GeneratedLearningUnit",
    "GeneratedQuestion",
    "IngestedDocument",
    "LLMClient",
    "LLMClientError",
    "LLMConfigurationError",
    "LLMContextChunk",
    "LLMQuestionCandidate",
    "LLMRequestError",
    "LLMResponseError",
    "NotConfiguredLLMClient",
    "ParseError",
    "ParsedDocument",
    "ParsedPage",
    "ParsedPdfDocument",
    "ParsedPdfPage",
    "PdfParserError",
    "QuestionLLMResult",
    "TextChunk",
    "ask_document_question",
    "chunk_pages",
    "generate_learning_units_for_document",
    "generate_question_candidates_with_llm",
    "generate_questions_for_learning_unit",
    "generate_questions_for_learning_unit_result",
    "get_parser",
    "ingest_parsed_document",
    "normalize_question_type",
    "parse_docx",
    "parse_markdown",
    "parse_pdf",
    "parse_pptx",
    "process_document",
    "process_pdf_document",
    "question_type_label",
    "save_learning_units",
    "save_questions",
    "search_chunks",
    "submit_answer",
]
