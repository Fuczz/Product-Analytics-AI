"""Plotly Dash analytics workspace, backed by the same PostgreSQL analytics model."""
import os

import dash_auth
import plotly.graph_objects as go
from dash import Dash, Input, Output, dcc, html
from .logging_config import configure_logging

configure_logging()

from . import analytics

GREEN = "#315f4b"
MUTED = "#78847c"
BG = "#f7f8f4"
USERNAME = os.getenv("DASH_USERNAME", "admin")
PASSWORD = os.getenv("DASH_PASSWORD", "dashboard123")
DASH_SECRET_KEY = os.getenv("DASH_SECRET_KEY", "dev-only-change-before-deploy")
if os.getenv("APP_ENV", "development").lower() == "production" and (
    not os.getenv("DASH_USERNAME") or not os.getenv("DASH_PASSWORD") or len(PASSWORD) < 12
    or not os.getenv("DASH_SECRET_KEY") or len(DASH_SECRET_KEY) < 32
    or PASSWORD.startswith("REPLACE_WITH") or DASH_SECRET_KEY.startswith("REPLACE_WITH")
):
    raise RuntimeError("Production Dash requires configured strong username, password, and secret key")

app = Dash(__name__, title="Mộc Analytics", update_title="Đang cập nhật…")
app.server.config["suppress_callback_exceptions"] = True
app.server.secret_key = DASH_SECRET_KEY
dash_auth.BasicAuth(app, {USERNAME: PASSWORD})
server = app.server

CARD = {"background": "white", "border": "1px solid #e7eae3", "borderRadius": "16px",
        "padding": "20px", "boxShadow": "0 14px 40px #203a2a0a"}
GRAPH_CONFIG = {"displayModeBar": False, "responsive": True}

app.layout = html.Div([
    html.Div([
        html.Div([html.Div("MỘC MARKET", className="brand"),
                  html.Div("PRODUCT ANALYTICS", className="kicker")]),
        html.A("← Mở trang quản trị", href="http://localhost:8501", className="admin-link"),
    ], className="topbar"),
    html.Main([
        html.Div([html.Div([html.Div("PHÂN TÍCH THƯƠNG MẠI", className="eyebrow"),
                            html.H1("Sức khỏe cửa hàng"),
                            html.P("Theo dõi hành vi khách hàng, chuyển đổi và tín hiệu doanh thu." )]),
                  dcc.Dropdown(id="period", options=[{"label": f"{d} ngày gần nhất", "value": d}
                    for d in (7, 30, 60, 90)], value=30, clearable=False,
                    style={"width": "190px", "color": "#26362d"})], className="title-row"),
        html.Div(id="kpis", className="kpis"),
        html.Div([html.Section([html.H3("Hoạt động và sản phẩm"),
                                dcc.Graph(id="activity", config=GRAPH_CONFIG)] , className="card span-2"),
                  html.Section([html.H3("Chuyển đổi theo funnel"),
                                dcc.Graph(id="funnel", config=GRAPH_CONFIG)], className="card")], className="charts-row"),
        html.Div([html.Section([html.H3("Retention theo cohort tuần"),
                                dcc.Graph(id="retention", config=GRAPH_CONFIG)], className="card span-2"),
                  html.Section([html.H3("Phân khúc khách hàng"),
                                dcc.Graph(id="segments", config=GRAPH_CONFIG)], className="card")], className="charts-row"),
        dcc.Tabs(id="analysis-tabs", value="search", children=[
            dcc.Tab(label="Tìm kiếm", value="search"),
            dcc.Tab(label="Phân khúc theo sở thích", value="preferences"),
        ]),
        html.Div(id="analysis-tab-content", style={"marginTop":"14px"}),
        html.Div("Nguồn dữ liệu: PostgreSQL · Cập nhật mỗi lần tải lại trang", className="footnote"),
    ], className="content")
], className="page")

app.index_string = """<!DOCTYPE html><html><head>{%metas%}<title>{%title%}</title>{%favicon%}{%css%}
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap" rel="stylesheet">
<style>*{box-sizing:border-box}body{margin:0;background:#f7f8f4;color:#1b2a21;font-family:'DM Sans',sans-serif}.page{min-height:100vh}.topbar{height:70px;background:#fff;border-bottom:1px solid #e7eae3;display:flex;align-items:center;justify-content:space-between;padding:0 max(calc((100vw - 1240px)/2),24px)}.brand{font:800 17px Manrope;color:#234837}.kicker{font-size:9px;letter-spacing:.16em;color:#849087;margin-top:3px}.admin-link{font-size:12px;text-decoration:none;font-weight:700;color:#315f4b}.content{max-width:1240px;margin:38px auto;padding:0 26px}.title-row{display:flex;justify-content:space-between;align-items:end;gap:20px;margin-bottom:22px}.eyebrow{font-size:10px;letter-spacing:.17em;font-weight:800;color:#547761}.title-row h1{font:800 clamp(28px,4vw,38px) Manrope;letter-spacing:-1px;margin:9px 0}.title-row p{color:#758179;font-size:13px;margin:0}.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:14px}.kpi{background:#fff;border:1px solid #e7eae3;border-radius:15px;padding:17px}.kpi-label{font-size:11px;color:#78847c}.kpi-value{font:800 23px Manrope;color:#234837;margin-top:7px}.charts-row{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin:14px 0}.card{background:#fff;border:1px solid #e7eae3;border-radius:16px;padding:17px;min-width:0;box-shadow:0 14px 40px #203a2a0a}.card h3{font:700 14px Manrope;margin:2px 0 10px}.span-2{grid-column:span 2}.footnote{text-align:right;font-size:10px;color:#89938c;padding:8px 0 30px}@media(max-width:800px){.kpis{grid-template-columns:repeat(2,1fr)}.charts-row{grid-template-columns:1fr}.span-2{grid-column:auto}.content{margin:24px auto;padding:0 14px}.title-row{align-items:start;flex-direction:column}.topbar{padding:0 16px}}</style></head><body>{%app_entry%}<footer>{%config%}{%scripts%}{%renderer%}</footer></body></html>"""


def _empty_figure(message: str = "Chưa có dữ liệu trong khoảng thời gian này") -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=message, x=.5, y=.5, xref="paper", yref="paper", showarrow=False,
                       font={"color": MUTED, "size": 12})
    fig.update_layout(height=285, margin={"l": 12, "r": 12, "t": 10, "b": 12},
                      xaxis={"visible": False}, yaxis={"visible": False})
    return fig


def _layout(fig: go.Figure, height: int = 290) -> go.Figure:
    fig.update_layout(height=height, margin={"l": 14, "r": 14, "t": 12, "b": 20},
                      paper_bgcolor="white", plot_bgcolor="white", font={"family": "DM Sans", "color": "#748078", "size": 10},
                      legend={"orientation": "h", "y": 1.12, "x": 0},
                      xaxis={"showgrid": False, "linecolor": "#e8ece7"},
                      yaxis={"gridcolor": "#eef1ed", "zeroline": False})
    return fig


@app.callback(Output("kpis", "children"), Output("activity", "figure"),
              Output("funnel", "figure"), Output("retention", "figure"),
              Output("segments", "figure"), Input("period", "value"))
def render(days: int):
    try:
        overview = analytics.overview(days)
        totals, daily = overview["totals"], overview["daily"]
        cards = [
            ("Khách hoạt động", f"{totals['active_users']:,}"),
            ("Phiên", f"{totals['sessions']:,}"),
            ("Sự kiện", f"{totals['events']:,}"),
            ("Đơn hàng", f"{totals['orders']:,}"),
            ("Doanh thu đã thanh toán", f"{totals['revenue']:,.0f} ₫"),
        ]
        kpis = [html.Div([html.Div(label, className="kpi-label"), html.Div(value, className="kpi-value")], className="kpi")
                for label, value in cards]
        activity = go.Figure()
        if daily:
            activity.add_trace(go.Scatter(x=[r["day"] for r in daily], y=[r["dau"] for r in daily],
                mode="lines", name="Khách hoạt động", line={"color": GREEN, "width": 2.5}, fill="tozeroy", fillcolor="rgba(49,95,75,0.07)"))
            activity.add_trace(go.Scatter(x=[r["day"] for r in daily], y=[r["product_views"] for r in daily],
                mode="lines", name="Lượt xem sản phẩm", line={"color": "#a2bd66", "width": 2}))
            activity.add_trace(go.Bar(x=[r["day"] for r in daily], y=[r["purchases"] for r in daily],
                name="Đơn mua", marker_color="#d5e8b2", opacity=.7, yaxis="y2"))
            activity.update_layout(yaxis2={"overlaying": "y", "side": "right", "showgrid": False})
            _layout(activity)
        else:
            activity = _empty_figure()
        funnel_data = analytics.funnel(days)
        funnel = go.Figure(go.Funnel(y=[r["label"] for r in funnel_data], x=[r["sessions"] for r in funnel_data],
            textinfo="value+percent initial", marker={"color": ["#d9e9bf", "#bad69a", "#91b77e", "#628b68", GREEN]},
            connector={"line": {"color": "#e3e9e0", "width": 1}})) if funnel_data else _empty_figure()
        if funnel_data:
            _layout(funnel, 300)
        retention_data = analytics.retention()
        if retention_data["matrix"]:
            z = [[None if x is None else x * 100 for x in row] for row in retention_data["matrix"]]
            labels = [f"{w} tuần" for w in retention_data["weeks"]]
            ret = go.Figure(go.Heatmap(z=z, x=labels, y=retention_data["cohorts"],
                colorscale=[[0, "#f0f3ed"], [.5, "#a7c38f"], [1, GREEN]], zmin=0, zmax=100,
                colorbar={"title": "%", "thickness": 8}, hovertemplate="Cohort %{y}<br>%{x}: %{z:.1f}%<extra></extra>"))
            ret.update_yaxes(autorange="reversed")
            _layout(ret, max(260, min(430, 35 * len(z) + 100)))
        else:
            ret = _empty_figure()
        segment_data = analytics.segments()
        seg = go.Figure(go.Pie(labels=[x["segment"] for x in segment_data], values=[x["customers"] for x in segment_data],
            hole=.66, sort=False, marker={"colors": [GREEN, "#8baa76", "#d0aa65", "#c5cec4"]},
            textinfo="percent", hovertemplate="%{label}<br>%{value} khách (%{percent})<extra></extra>")) if segment_data else _empty_figure()
        if segment_data:
            _layout(seg, 300)
        return kpis, activity, funnel, ret, seg
    except Exception as exc:
        message = f"Không tải được dữ liệu: {exc}"
        empty = _empty_figure(message)
        return [html.Div(message, className="kpi")], empty, empty, empty, empty


@app.callback(Output("analysis-tab-content", "children"), Input("analysis-tabs", "value"), Input("period", "value"))
def render_analysis_tab(tab: str, days: int):
    try:
        if tab == "search":
            data=analytics.search_insights(days)
            if not data["total_searches"]:
                return html.Div("Chưa có truy vấn tìm kiếm được ghi nhận trong khoảng này.",className="card")
            queries=data["top_queries"]
            query_fig=go.Figure(go.Bar(x=[r["searches"] for r in queries],y=[r["query"] for r in queries],
              orientation="h",marker_color=GREEN,customdata=[[r["no_result_rate"],r["click_rate"],r["purchase_rate"]] for r in queries],
              hovertemplate="%{y}<br>Tìm: %{x}<br>Không kết quả: %{customdata[0]:.0%}<br>Click: %{customdata[1]:.0%}<br>Mua: %{customdata[2]:.0%}<extra></extra>"))
            query_fig.update_yaxes(autorange="reversed")
            _layout(query_fig, max(270, 30*len(queries)+80))
            modes=data["by_mode"]
            mode_fig=go.Figure()
            for metric,label,color in (("click_rate","Tìm → xem","#79a866"),("purchase_rate","Tìm → mua",GREEN)):
                mode_fig.add_trace(go.Bar(x=[r["mode"] for r in modes],y=[r[metric]*100 for r in modes],name=label,marker_color=color))
            mode_fig.update_layout(barmode="group",yaxis_title="Tỷ lệ (%)")
            _layout(mode_fig)
            rising=data["rising_queries"]
            rising_table=html.Div([html.H3("Truy vấn tăng gần đây"),html.Ul([
              html.Li(f"{r['query']} · {r['last_7_days']} lượt/7 ngày trước, so với {r['prior_7_days']} lượt tuần trước")
              for r in rising] or [html.Li("Chưa đủ dữ liệu để xác định xu hướng.")])],className="card")
            kpis=html.Div([
              html.Div([html.Div("Lượt tìm",className="kpi-label"),html.Div(f"{data['total_searches']:,}",className="kpi-value")],className="kpi"),
              html.Div([html.Div("Không có kết quả",className="kpi-label"),html.Div(f"{data['no_result_rate']:.1%}",className="kpi-value")],className="kpi"),
              html.Div([html.Div("Tìm → xem",className="kpi-label"),html.Div(f"{data['click_rate']:.1%}",className="kpi-value")],className="kpi"),
              html.Div([html.Div("Tìm → mua",className="kpi-label"),html.Div(f"{data['purchase_rate']:.1%}",className="kpi-value")],className="kpi"),
            ],className="kpis")
            return html.Div([kpis,html.Div([html.Section([html.H3("Truy vấn phổ biến"),dcc.Graph(figure=query_fig,config=GRAPH_CONFIG)],className="card span-2"),
              html.Section([html.H3("So sánh chế độ tìm kiếm"),dcc.Graph(figure=mode_fig,config=GRAPH_CONFIG)],className="card")],className="charts-row"),rising_table])

        clusters=analytics.segments(mode="preference")
        if not clusters:
            return html.Div("Chưa đủ sản phẩm đã vector hóa và tương tác mua sắm để phân cụm theo sở thích.",className="card")
        scatter=go.Figure()
        for segment in clusters:
            points=segment["points"]
            scatter.add_trace(go.Scatter(x=[p["x"] for p in points],y=[p["y"] for p in points],mode="markers",
              name=segment["segment"],marker={"size":8,"opacity":.65},
              hovertemplate=segment["segment"]+"<extra></extra>"))
        scatter.update_layout(xaxis_title="Thành phần sở thích 1",yaxis_title="Thành phần sở thích 2")
        _layout(scatter,430)
        membership_similarity=clusters[0]["rfm_membership_similarity"]
        if membership_similarity>=0.99:
            signal_note=html.Div([html.Strong("Lưu ý về dữ liệu: "),
              f"phân nhóm hiện gần như trùng với RFM ({membership_similarity:.0%}). Tương tác sở thích hiện chưa đủ đa dạng để làm thay đổi thành viên cụm; danh mục nổi bật chỉ mô tả mối quan tâm ghi nhận được."],
              className="card footnote")
        else:
            signal_note=html.Div([html.Strong("Ảnh hưởng sở thích: "),
              f"độ tương đồng thành viên với RFM là {membership_similarity:.0%}; silhouette thay đổi {clusters[0]['silhouette_delta']:+.3f}."],
              className="card footnote")
        cards=[]
        for segment in clusters:
            cards.append(html.Section([html.H3(segment["description"]),
              html.P(f"{segment['customers']:,} khách · {segment['pct']:.1%}"),
              html.P(f"Danh mục nổi bật: {segment['favorite_category']}"),
              html.P(f"Đơn trung bình: {segment['avg_orders']:.2f} · Doanh thu: {segment['avg_revenue']:,.0f} ₫"),
              html.P(f"Silhouette {segment['silhouette']:.3f}",className="footnote")],className="card") )
        return html.Div([signal_note,html.Section([html.H3("Bản đồ sở thích khách hàng (PCA 2D)"),dcc.Graph(figure=scatter,config=GRAPH_CONFIG)],className="card"),
                         html.Div(cards,className="charts-row")])
    except Exception as exc:
        return html.Div(f"Không tải được phân tích: {exc}",className="card")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8050, debug=False)
