"""Buffered Python SDK example for commerce behavior event ingestion.

host / write_key default to the ANALYTICS_HOST / ANALYTICS_WRITE_KEY environment
variables, so the same code works locally and against a deployed API.
"""
import os
import uuid
from datetime import datetime, timezone

import requests


class CommerceAnalytics:
    def __init__(self, host=None, write_key=None, flush_at=10,
                 anonymous_id=None, session_id=None):
        host=host or os.getenv("ANALYTICS_HOST","http://localhost:8000")
        write_key=write_key or os.getenv("ANALYTICS_WRITE_KEY","demo-write-key")
        self.host=host.rstrip("/");self.key=write_key;self.flush_at=flush_at;self.queue=[]
        self.anonymous_id=anonymous_id or str(uuid.uuid4())
        self.session_id=session_id or str(uuid.uuid4())

    def new_session(self):
        self.session_id=str(uuid.uuid4())

    def track(self,event_name,properties=None,device="web",source=None,schema_version=1):
        self.queue.append({"event_id":str(uuid.uuid4()),"anonymous_id":self.anonymous_id,
          "session_id":self.session_id,"event_name":event_name,"schema_version":schema_version,
          "ts":datetime.now(timezone.utc).isoformat(),
          "properties":properties or {},"device":device,"source":source})
        if len(self.queue)>=self.flush_at:return self.flush()

    def flush(self):
        if not self.queue:return None
        response=requests.post(f"{self.host}/track/batch",json=self.queue,
          headers={"X-Write-Key":self.key},timeout=15)
        response.raise_for_status();self.queue=[];return response.json()
