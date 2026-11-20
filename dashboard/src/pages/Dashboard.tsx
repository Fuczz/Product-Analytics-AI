import { useQuery } from '@tanstack/react-query';
import ReactECharts from 'echarts-for-react';
import { Bell, Download, Package, ShoppingBag, UsersRound, Wallet } from 'lucide-react';
import { Link, useOutletContext } from 'react-router-dom';
import { api } from '../api/client';
import { useAuth } from '../auth/AuthProvider';
import { QueryState } from '../components/States';

type Ctx={days:number};
const money=(v:number)=>new Intl.NumberFormat('vi-VN',{style:'currency',currency:'VND',maximumFractionDigits:0}).format(v||0);

export function Dashboard(){
 const {days}=useOutletContext<Ctx>();const {can}=useAuth();
 const overview=useQuery({queryKey:['overview',days],queryFn:()=>api.overview(days)});
 const funnel=useQuery({queryKey:['funnel',days],queryFn:()=>api.funnel(days)});
 const segments=useQuery({queryKey:['segments'],queryFn:api.segments});
 const alerts=useQuery({queryKey:['alerts'],queryFn:api.alerts});
 const o=overview.data;const total=o?.totals;
 const number=(v:number)=>new Intl.NumberFormat('vi-VN').format(v||0);
 const kpis=[{label:'Doanh thu đã thanh toán',value:money(total?.revenue??0),hint:'Trong khoảng thời gian chọn',icon:Wallet,tone:'blue'},
  {label:'Đơn hàng',value:number(total?.orders??0),hint:'Đơn chưa bị hủy',icon:ShoppingBag,tone:'green'},
  {label:'Khách truy cập hoạt động',value:number(total?.active_users??0),hint:'Khách/thiết bị có sự kiện',icon:UsersRound,tone:'orange'},
  {label:'Phiên truy cập',value:number(total?.sessions??0),hint:`${number(total?.events??0)} sự kiện`,icon:Package,tone:'purple'}];
 const lineOption={tooltip:{trigger:'axis'},legend:{data:['Lượt xem sản phẩm','Đặt hàng']},grid:{left:20,right:20,top:42,bottom:28,containLabel:true},xAxis:{type:'category',data:o?.daily.map(x=>x.day)??[],axisLabel:{hideOverlap:true}},yAxis:{type:'value',splitLine:{lineStyle:{color:'#edf0f5'}}},series:[{name:'Lượt xem sản phẩm',type:'line',smooth:true,areaStyle:{opacity:.08},data:o?.daily.map(x=>x.product_views)??[],color:'#4d6be4'},{name:'Đặt hàng',type:'line',smooth:true,data:o?.daily.map(x=>x.purchases)??[],color:'#24a98a'}]};
 const funnelOption={tooltip:{trigger:'item'},series:[{type:'funnel',left:'8%',top:15,bottom:15,width:'84%',sort:'descending',gap:7,label:{show:true,position:'inside',formatter:(p:any)=>`${p.name} · ${p.value}`,color:'#fff'},data:funnel.data?.map((x,i)=>({name:x.label,value:x.sessions,itemStyle:{color:['#4d6be4','#647ee5','#20a989','#e7a344','#dc626b'][i]}}))??[]}]};
 const segmentOption={tooltip:{trigger:'item'},legend:{bottom:0},series:[{type:'pie',radius:['42%','70%'],data:segments.data?.map(x=>({name:x.segment,value:x.customers}))??[]}]};
 const csv=()=>{if(!o)return;const rows=[['day','visitors','events','product_views','add_to_cart','purchases'],...o.daily.map(x=>[x.day,x.dau,x.events,x.product_views,x.add_to_cart,x.purchases])];const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([rows.map(r=>r.join(',')).join('\n')],{type:'text/csv'}));a.download='commerce-analytics.csv';a.click();};
 return <div className="dashboard-page"><div className="page-heading"><div><div className="eyebrow">MỘC MARKET / {days} NGÀY</div><h1>Tổng quan thương mại</h1><p>Theo dõi doanh thu, đơn hàng và hành trình mua sắm của khách hàng.</p></div><button className="button secondary" onClick={csv}><Download size={16}/> Xuất CSV</button></div>
  <QueryState query={overview}><div className="kpi-grid">{kpis.map((k,i)=><article className="kpi-card" key={k.label}><div className="kpi-top"><span>{k.label}</span><i className={`kpi-icon ${k.tone}`}><k.icon size={18}/></i></div><strong>{k.value}</strong><small>{k.hint}</small><span className="kpi-index">0{i+1}</span></article>)}</div></QueryState>
  <div className="dashboard-grid charts-row"><section className="panel span-8"><div className="panel-heading"><div><h3>Hành vi mua sắm theo ngày</h3><p>Lượt xem sản phẩm và sự kiện đặt hàng</p></div><span className="live-dot">● Dữ liệu cửa hàng</span></div><QueryState query={overview} empty={!o?.daily.length}><ReactECharts option={lineOption} style={{height:280}} notMerge/></QueryState></section><section className="panel span-4"><div className="panel-heading"><div><h3>Phân khúc khách hàng</h3><p>Theo RFM / KMeans</p></div><Link to="/segments" className="text-link">Chi tiết</Link></div><QueryState query={segments} empty={!segments.data?.length}><ReactECharts option={segmentOption} style={{height:280}}/></QueryState></section></div>
  <div className="dashboard-grid"><section className="panel span-7"><div className="panel-heading"><div><h3>Funnel mua hàng</h3><p>Tìm bước khách rời khỏi hành trình</p></div><Link to="/funnel" className="text-link">Chi tiết</Link></div><QueryState query={funnel} empty={!funnel.data?.length}><ReactECharts option={funnelOption} style={{height:300}}/></QueryState></section>{can('alerts:view')&&<section className="panel span-5"><div className="panel-heading"><div><h3>Cảnh báo gần đây</h3><p>Biến động lưu lượng và chuyển đổi</p></div><Link to="/alerts" className="text-link">Tất cả <Bell size={14}/></Link></div><QueryState query={alerts} empty={!alerts.data?.length}><div className="alert-list">{alerts.data?.slice(0,5).map((a,i)=><div className="alert-item" key={`${a.metric}-${i}`}><span className={`alert-mark ${Math.abs(a.zscore)>3?'danger':'warning'}`}><Bell size={15}/></span><span><b>{a.metric.replace(/_/g,' ').toUpperCase()} giảm</b><small>{a.day} · z-score {a.zscore}</small><p>{a.message}</p></span></div>)}</div></QueryState></section>}</div>
 </div>;
}
