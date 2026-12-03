"""Make one real LLM call (Gemini or local Ollama) and assert the generated path was used.

Run in the API container:  docker compose exec api python -m scripts.test_llm
Never prints the API key.
"""
import sys

from app import ai, llm


def main() -> int:
    chosen = llm.backend()
    if chosen.provider == "none":
        print("No LLM configured (set GEMINI_API_KEY, or LLM_PROVIDER=ollama with OLLAMA_BASE_URL); "
              "no request was sent.", file=sys.stderr)
        return 2
    ai.clear_cache()
    result = ai.generate(days=30)
    expected = f"{chosen.provider}_rag"
    if result.get("source") != expected:
        print(f"The request fell back to rule-based instead of {expected} (model {chosen.model}). "
              "Check the API logs for llm_request_failed.", file=sys.stderr)
        return 1
    print(f"LLM call succeeded; source={result['source']} model={result['model']}")
    print("Numeric sentences removed:", result.get("llm_numeric_removed", 0))
    print("Summary:", result["summary"])
    print("Bottleneck:", result["bottleneck"]["from"], "→", result["bottleneck"]["to"],
          f"({result['bottleneck']['conv']:.1%})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
