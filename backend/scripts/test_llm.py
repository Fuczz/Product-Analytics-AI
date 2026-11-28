"""Make one configured local Ollama RAG call and assert the generated path was used."""
import os
import sys

from app.ai import generate


def main() -> int:
    if not os.getenv("OLLAMA_BASE_URL"):
        print("OLLAMA_BASE_URL is not configured; no local model request was sent.", file=sys.stderr)
        return 2
    result = generate(days=7)
    if result.get("source") != "ollama_rag":
        print("The request completed through rule-based fallback, not local Ollama RAG.", file=sys.stderr)
        return 1
    print("Local Ollama RAG call succeeded; source=ollama_rag")
    print("Summary:", result["summary"])
    print("Bottleneck:", result["bottleneck"].get("from"), "→", result["bottleneck"].get("to"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
