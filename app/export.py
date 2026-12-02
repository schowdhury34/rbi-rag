"""Session transcript exporters (plain text and JSON)."""

import json
from datetime import datetime


def chat_to_text(messages: list[dict]) -> str:
    lines = [
        "RBI Circular Assistant - Chat Export",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "-" * 60,
        "",
    ]
    for msg in messages:
        role = "User" if msg["role"] == "user" else "Assistant"
        lines.append(f"{role}:")
        lines.append(msg["content"])
        if msg.get("sources"):
            lines.append("Sources:")
            for s in msg["sources"]:
                url = s.get("detail_url") or s.get("pdf_url") or ""
                url_part = f" | {url}" if url else ""
                lines.append(
                    f"  - {s.get('subject') or s.get('circular_no', 'N/A')} "
                    f"({s.get('circular_no', 'N/A')}, {s.get('date', 'N/A')}, p.{s.get('page', 'N/A')}){url_part}"
                )
        lines.append("")
    return "\n".join(lines)


def chat_to_json(messages: list[dict]) -> str:
    payload = {
        "exported_at": datetime.now().isoformat(),
        "messages": messages,
    }
    return json.dumps(payload, indent=2, default=str)
