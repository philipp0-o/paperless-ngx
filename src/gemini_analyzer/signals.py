"""Signal handlers for invoking the Gemini API after document consumption."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import requests
from django.conf import settings
from django.dispatch import receiver

from documents.models import Correspondent, CustomField, CustomFieldInstance, Document
from documents.signals import document_consumption_finished

logger = logging.getLogger("paperless.gemini_analyzer")

GEMINI_API_KEY = getattr(settings, "GEMINI_API_KEY", None)
GEMINI_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-2.5-flash-preview-09-2025:generateContent"
)

JSON_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "counterparty_name": {
            "type": "STRING",
            "description": "The full legal name of the other party (not our company).",
        },
        "contract_status": {
            "type": "STRING",
            "description": "The current status (e.g., Active, Expired, Template).",
        },
        "main_category": {
            "type": "STRING",
            "description": "The main department or category (e.g., Sales, Purchasing, R&D, IP).",
        },
        "contract_type_detail": {
            "type": "STRING",
            "description": "The specific type of contract (e.g., Software License Agreement, NDA, Consultancy Contract).",
        },
        "counterparty_type": {
            "type": "STRING",
            "description": "The type of counterparty (e.g., Corporation, University, Individual, Investor).",
        },
        "start_date": {
            "type": "STRING",
            "description": "The contract's effective or start date, in YYYY-MM-DD format. Null if not found.",
        },
        "end_date": {
            "type": "STRING",
            "description": "The contract's end or expiration date, in YYYY-MM-DD format. Null if not found or perpetual.",
        },
        "auto_renewal": {
            "type": "BOOLEAN",
            "description": "True if the contract renews automatically, False otherwise.",
        },
        "termination_notice": {
            "type": "STRING",
            "description": "The notice period required for termination (e.g., '3 months to year-end'). Null if not found.",
        },
        "project_context": {
            "type": "STRING",
            "description": "Any specific project name or context mentioned (e.g., 'Project Phoenix'). Null if not found.",
        },
    },
    "propertyOrdering": [
        "counterparty_name",
        "contract_status",
        "main_category",
        "contract_type_detail",
        "counterparty_type",
        "start_date",
        "end_date",
        "auto_renewal",
        "termination_notice",
        "project_context",
    ],
}


def _parse_custom_field_value(field: CustomField, raw_value: Any) -> Any:
    """Convert raw Gemini output into a value suitable for the custom field."""

    if raw_value is None:
        return None

    data_type = field.data_type

    if data_type == CustomField.FieldDataType.DATE and isinstance(raw_value, str):
        try:
            return datetime.strptime(raw_value, "%Y-%m-%d").date()
        except ValueError:
            logger.warning(
                "Gemini Analyzer: invalid date '%s' for field '%s'", raw_value, field.name
            )
            return None

    if data_type == CustomField.FieldDataType.BOOL:
        if isinstance(raw_value, bool):
            return raw_value
        if isinstance(raw_value, str):
            lowered = raw_value.strip().lower()
            if lowered in {"true", "yes", "1"}:
                return True
            if lowered in {"false", "no", "0"}:
                return False
        return bool(raw_value)

    if data_type in {
        CustomField.FieldDataType.STRING,
        CustomField.FieldDataType.URL,
        CustomField.FieldDataType.SELECT,
        CustomField.FieldDataType.LONG_TEXT,
        CustomField.FieldDataType.MONETARY,
    }:
        return str(raw_value).strip()

    if data_type in {CustomField.FieldDataType.INT, CustomField.FieldDataType.FLOAT}:
        try:
            return float(raw_value) if data_type == CustomField.FieldDataType.FLOAT else int(raw_value)
        except (TypeError, ValueError):
            logger.warning(
                "Gemini Analyzer: invalid numeric value '%s' for field '%s'",
                raw_value,
                field.name,
            )
            return None

    return raw_value


def _store_custom_field(document: Document, field: CustomField, value: Any) -> None:
    """Persist a parsed value to the correct backing column for the custom field."""

    value_field = CustomFieldInstance.get_value_field_name(field.data_type)
    defaults = {name: None for name in CustomFieldInstance.TYPE_TO_DATA_STORE_NAME_MAP.values()}
    defaults[value_field] = value

    CustomFieldInstance.objects.update_or_create(
        document=document,
        field=field,
        defaults=defaults,
    )


def _get_gemini_analysis(content: str) -> dict[str, Any] | None:
    """Call the Gemini API to analyse document content."""

    if not GEMINI_API_KEY:
        logger.error("Gemini Analyzer: GEMINI_API_KEY is not configured.")
        return None

    system_prompt = (
        "You are an AI assistant specialized in legal and contract analysis. "
        "Your task is to extract specific metadata from the provided contract text. "
        "You MUST return ONLY a valid JSON object matching the requested schema, "
        "with no explanatory text, markdown, or any other characters before or after the JSON."
    )

    user_prompt = (
        "Please analyze the following contract text and extract the metadata based on the provided JSON schema.\n"
        "If a value is not found, use null (except for booleans, use false).\n\n"
        "CONTRACT TEXT:\n---\n"
        f"{content[:10000]}\n---\n"
    )

    payload = {
        "contents": [{"parts": [{"text": user_prompt}]}],
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": JSON_SCHEMA,
        },
    }

    try:
        response = requests.post(
            GEMINI_API_URL,
            headers={"Content-Type": "application/json"},
            params={"key": GEMINI_API_KEY},
            json=payload,
            timeout=60,
        )
        response.raise_for_status()

        result = response.json()
        if not result.get("candidates"):
            logger.error("Gemini Analyzer: Gemini API returned no candidates.")
            return None

        json_text = result["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(json_text)
    except requests.RequestException as exc:
        logger.error("Gemini Analyzer: error calling Gemini API: %s", exc)
    except (KeyError, json.JSONDecodeError) as exc:
        logger.error("Gemini Analyzer: invalid response from Gemini API: %s", exc)
    except Exception:  # pragma: no cover - guard unexpected issues
        logger.exception("Gemini Analyzer: unexpected error while parsing Gemini response")

    return None


def _apply_analysis(document: Document, data: dict[str, Any]) -> None:
    """Apply Gemini metadata to the document and its custom fields."""

    logger.info("Gemini Analyzer: applying extracted data to document %s", document.id)

    counterparty_name = data.get("counterparty_name")
    if counterparty_name:
        correspondent, created = Correspondent.objects.get_or_create(name=counterparty_name)
        document.correspondent = correspondent
        document.save(update_fields=["correspondent"])
        logger.info(
            "Gemini Analyzer: set correspondent '%s' (created=%s)",
            counterparty_name,
            created,
        )

    field_names = [name for name, value in data.items() if value is not None]
    if not field_names:
        return

    custom_fields = {
        field.name: field
        for field in CustomField.objects.filter(name__in=field_names)
    }

    for field_name, raw_value in data.items():
        field = custom_fields.get(field_name)
        if not field or raw_value is None:
            continue

        parsed_value = _parse_custom_field_value(field, raw_value)
        if parsed_value is None:
            continue

        _store_custom_field(document, field, parsed_value)
        logger.info(
            "Gemini Analyzer: set custom field '%s' to '%s'",
            field_name,
            parsed_value,
        )


@receiver(document_consumption_finished)
def process_document_with_gemini(
    sender: type,
    document: Document,
    **_: Any,
) -> None:
    """React to document consumption and enrich metadata via Gemini."""

    logger.info("Gemini Analyzer: received signal for document %s", document.id)

    if not document.content:
        logger.warning("Gemini Analyzer: document %s has no text content to analyse", document.id)
        return

    extracted = _get_gemini_analysis(document.content)
    if not extracted:
        logger.warning("Gemini Analyzer: no data extracted for document %s", document.id)
        return

    _apply_analysis(document, extracted)

