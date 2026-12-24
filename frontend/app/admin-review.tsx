"use client";
import {useEffect,useState} from "react";
import {FileText} from "lucide-react";
import {api,Badge,datestr,Empty,Field,formData,human,Modal,Notice,useAction,useData,val,type Item,type Site} from "./shared";
type QueueItem=Item&{site_name:string;version:number;pdf_url:string};

export default function PDFDocuments({site,reports=false}:{site:Site;reports?:boolean}){
  const [revision,bump]=useState(0),[filter,setFilter]=useState(""),[query,setQuery]=useState(""),[decision,setDecision]=useState<QueueItem|null>(null);
  const queue=useData<QueueItem[]>("/admin/pdfs",revision);
  useEffect(()=>{
    const refresh=()=>{if(document.visibilityState==="visible")bump(n=>n+1);};
    const timer=window.setInterval(refresh,15000);
    window.addEventListener("focus",refresh);
    return ()=>{window.clearInterval(timer);window.removeEventListener("focus",refresh);};
  },[]);
  const available=(queue.value||[]).filter(r=>r.site_id===site.id&&(!reports||r.kind==="report"));
  const rows=available.filter(r=>(!filter||r.status===filter)&&r.title.toLowerCase().includes(query.toLowerCase()));
  return <><Notice error={queue.error}/><section className="surface"><div className="surfaceHead"><h2>PDF documents</h2><span className="muted">{available.filter(r=>r.status==="submitted_for_approval").length??"—"} pending</span></div><div className="filters">
    <select aria-label="Filter by review status" value={filter} onChange={e=>setFilter(e.target.value)}><option value="submitted_for_approval">Awaiting review</option><option value="approved">Approved</option><option value="rejected">Rejected</option><option value="">All decisions</option></select><input aria-label="Search PDF queue" type="search" placeholder="Search PDF queue" value={query} onChange={e=>setQuery(e.target.value)}/></div>
    {rows.length?<div className="tableScroll"><table><thead><tr><th>PDF document</th><th>Site</th><th>Submitted</th><th>Status</th><th>Review</th></tr></thead><tbody>{rows.map(r=><tr key={r.id}><td><a className="tableLink pdfLink" href={r.pdf_url} target="_blank" rel="noreferrer"><FileText size={16}/>{r.title}</a></td><td>{r.site_name}</td><td>{datestr(r.created_at)}</td><td><Badge value={r.status}/></td><td><button onClick={()=>setDecision(r)}>{r.status==="submitted_for_approval"?"Review PDF":"View decision"}</button></td></tr>)}</tbody></table></div>:<Empty title={queue.value?"No PDFs match this view":"Loading PDF queue…"} detail={filter==="submitted_for_approval"?"Manager-submitted PDFs appear here for a recorded decision.":undefined}/>}</section>{decision&&<PDFReview item={decision} close={()=>setDecision(null)} finished={()=>{setDecision(null);bump(n=>n+1);}}/>}</>;
}
function PDFReview({item,close,finished}:{item:QueueItem;close:()=>void;finished:()=>void}){
  const a=useAction(),[status,setStatus]=useState("approved");
  const previous=Array.isArray(item.data.history)?item.data.history as {reason?:string;to?:string;at?:string}[]:[];
  return <Modal title={item.title} close={close} wide><div className="stack"><div className="recordMeta"><Badge value={item.status}/><span>{item.site_name}</span><span>Revision {item.version}</span></div>
    <a href={item.pdf_url} rel="noreferrer" target="_blank" className="btn"><FileText size={16}/>Open PDF</a>
    {previous.filter(x=>x.to==="approved"||x.to==="rejected").map((x,i)=><div className="history" key={i}><strong>{human(x.to)}</strong><small>{datestr(x.at)}</small><p>{x.reason}</p></div>)}
    {item.status==="submitted_for_approval"&&<form onSubmit={e=>{const f=formData(e);void a.run(async()=>{await api("/sites/"+item.site_id+"/records/"+item.id+"/review","POST",{status,reason:val(f,"reason")||null,version:item.version});finished();});}}>
    <Field label="Review decision"><select value={status} onChange={e=>setStatus(e.target.value)}><option value="approved">Approve</option><option value="rejected">Reject</option></select></Field><Field label="Review notes" hint={status==="rejected"?"Give the manager a reason for rejection.":undefined}><textarea name="reason" required={status==="rejected"}/></Field><Notice error={a.error}/><button className="primary" disabled={a.busy}>{a.busy?"Saving…":"Record PDF decision"}</button></form>}</div></Modal>;
}
