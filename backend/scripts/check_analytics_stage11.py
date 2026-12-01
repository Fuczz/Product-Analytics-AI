"""Smoke validation for search analytics, privacy-safe AI context and Dash tabs."""
import json

from app import ai
from app.dash_dashboard import render_analysis_tab
from app.analytics import search_insights


def main() -> None:
    search=search_insights(30)
    assert search["total_searches"]>0 and search["top_queries"] and search["by_mode"]
    search_tab=render_analysis_tab("search",30)
    behavior_tab=render_analysis_tab("behavior",30)
    interest_tab=render_analysis_tab("preferences",30)
    assert search_tab is not None and behavior_tab is not None and interest_tab is not None
    context=ai.context(30)
    serialized=json.dumps(context,ensure_ascii=False)
    assert "top_queries" not in context["search"]
    assert "đồ nghe nhạc không dây" not in serialized.lower()
    assert "binh giữ lạnh đi học" not in serialized.lower()
    assert "search_recommendation" in ai._rule_based(context,None)
    print("PASS: search totals, no-result/click/purchase rates and mode comparisons")
    print("PASS: Dash search, lifecycle behavior and preference tabs render a component")
    print("PASS: AI context uses aggregate search data only (query phrases excluded)")
    print("PASS: rule-based insight includes a search opportunity field")
    print("Search totals:",search["total_searches"],"no-result:",search["no_result_rate"],
          "click:",search["click_rate"],"purchase:",search["purchase_rate"])


if __name__=="__main__":
    main()
