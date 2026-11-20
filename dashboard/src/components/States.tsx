import { useQuery } from '@tanstack/react-query';
import { AlertCircle, RefreshCw } from 'lucide-react';
import type { ReactNode } from 'react';
export function QueryState({ query, children, empty }: { query: ReturnType<typeof useQuery<any>>; children: ReactNode; empty?: boolean }) {
  if (query.isLoading) return <div className="skeleton-grid"><div className="skeleton"/><div className="skeleton"/><div className="skeleton wide"/></div>;
  if (query.isError) return <div className="state-card error-state"><AlertCircle/><div><b>Không tải được dữ liệu</b><p>{query.error instanceof Error ? query.error.message : 'Có lỗi xảy ra.'}</p></div><button className="button secondary" onClick={() => query.refetch()}><RefreshCw size={15}/> Thử lại</button></div>;
  if (empty) return <div className="state-card">Chưa có dữ liệu cho khoảng thời gian đã chọn.</div>;
  return <>{children}</>;
}
