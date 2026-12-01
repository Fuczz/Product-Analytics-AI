/** Browser/Node 18+ example; keep the ingestion write key on a trusted server. */
class CommerceAnalytics {
  constructor({ host = "http://localhost:8000", writeKey = "demo-write-key", flushAt = 10,
    anonymousId = crypto.randomUUID(), sessionId = crypto.randomUUID() } = {}) {
    Object.assign(this,{host:host.replace(/\/$/,""),writeKey,flushAt,queue:[],anonymousId,sessionId});
  }
  newSession(){this.sessionId=crypto.randomUUID();}
  track(eventName,properties={},schemaVersion=1){
    this.queue.push({event_id:crypto.randomUUID(),anonymous_id:this.anonymousId,session_id:this.sessionId,
      event_name:eventName,schema_version:schemaVersion,ts:new Date().toISOString(),properties,device:"web"});
    if(this.queue.length>=this.flushAt)return this.flush();
  }
  async flush(){
    if(!this.queue.length)return;
    const response=await fetch(`${this.host}/track/batch`,{method:"POST",body:JSON.stringify(this.queue),
      headers:{"Content-Type":"application/json","X-Write-Key":this.writeKey}});
    if(!response.ok)throw new Error(await response.text());
    this.queue=[];return response.json();
  }
}
if(typeof module!=="undefined")module.exports=CommerceAnalytics;
