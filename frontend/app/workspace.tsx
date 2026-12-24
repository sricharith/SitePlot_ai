"use client";
import { useState } from "react";
import { FileText, Search, Plus, Download, Mic, Paperclip, Send, MessageSquare } from "lucide-react";
import { api, apiPath, Badge, Cites, datestr, Empty, Field, formData, human, ids, Modal, Notice, RichText, today, useAction, useData, val, type Item, type OpenRecord, type Panel, type Site, type User } from "./shared";
import { Capture, names, type Composer } from "./capture";

const areas:Partial<Record<Panel,{kinds:string[];add:Composer[];title:string}>>={
  "Site Diary":{kinds:["observation","audio","transcript","event"],add:["observation","audio"],title:"Diary entries"},
  "Documents":{kinds:["document","document_section","audio","transcript"],add:["document","audio"],title:"Documents and audio"},
  "Schedule & Progress":{kinds:["schedule","event","deviation"],add:["document","observation"],title:"Schedule records"},
  "Deviations & Risks":{kinds:["deviation","contradiction"],add:["observation","task","report"],title:"Findings"},
  "Claims & Approvals":{kinds:["claim","report"],add:["claim"],title:"Notices and submissions"},
  "Claims & Notices":{kinds:["claim"],add:["claim"],title:"Notice drafts"},
  "Daily Reports":{kinds:["report"],add:["report"],title:"Report register"},
  "Reports":{kinds:["report"],add:["report"],title:"Report register"},
  "Tasks":{kinds:["task"],add:["task"],title:"Action register"},
  "Project Memory":{kinds:[],add:["document"],title:"Evidence register"}
};
export function RecordsPanel({panel,site,records,refresh,open,user}:{panel:Panel;site:Site;records?:Item[];refresh:()=>void;open:OpenRecord;user:User}) {
  const [q,setQ]=useState(""),[kind,setKind]=useState(""),[status,setStatus]=useState(""),[compose,setCompose]=useState<Composer|null>(null);
  const area=areas[panel]||areas["Project Memory"]!,applicable=(records||[]).filter(r=>r.kind!=="photo"&&(!area.kinds.length||area.kinds.includes(r.kind))),options=[...new Set(applicable.map(r=>r.kind))],statuses=[...new Set(applicable.map(r=>r.status))];
  const filtered=applicable.filter(r=>(!kind||r.kind===kind)&&(!status||r.status===status)&&[r.title,r.body,r.kind,String(r.id)].join(" ").toLowerCase().includes(q.toLowerCase()));
  return <section className="surface"><header className="surfaceHead"><h2>{area.title}</h2><div className="actions">{user.role==="SITE_MANAGER"&&area.add.map((m,i)=><button key={m} className={i===0?"primary":""} onClick={()=>setCompose(m)}><Plus size={15}/>{names[m]}</button>)}</div></header>
  <div className="filters"><label className="search"><Search size={16}/><input type="search" placeholder="Search records" aria-label="Search records" value={q} onChange={e=>setQ(e.target.value)}/></label>{options.length>1&&<select aria-label="Filter by type" value={kind} onChange={e=>setKind(e.target.value)}><option value="">All types</option>{options.map(k=><option key={k} value={k}>{human(k)}</option>)}</select>}{statuses.length>0&&<select aria-label="Filter by status" value={status} onChange={e=>setStatus(e.target.value)}><option value="">All statuses</option>{statuses.map(k=><option key={k} value={k}>{human(k)}</option>)}</select>}</div>
  {filtered.length?<div className="tableScroll"><table><thead><tr><th>Record</th><th>Type</th><th>Status</th><th>Created</th></tr></thead><tbody>{filtered.map(r=><tr key={r.id}><td><button className="tableLink" onClick={()=>open(r.id)}><span className="docIcon"><FileText size={16}/></span>{r.title}</button></td><td>{human(r.kind)}</td><td><Badge value={r.status}/></td><td>{datestr(r.created_at)}</td></tr>)}</tbody></table></div>:<Empty title={!records?"Loading records…":applicable.length?"No matching records":"No records yet"} detail={applicable.length?"Try a different search or filter.":panel==="Deviations & Risks"?"Findings appear when a site observation or document supports them.":panel.startsWith("Claims")?"Prepare a notice from a recorded deviation.":undefined}/>}
  {compose&&<Capture mode={compose} site={site} records={records||[]} close={()=>setCompose(null)} done={r=>{setCompose(null);refresh();open(r.id);}}/>}</section>;
}
type Check = {item:string;status:string;evidence_ids:number[]};
type History = {status?:string;reason?:string;body?:string;title?:string;version?:number;at?:string;created_at?:string};
function transitions(r:Item,admin:boolean):string[] {
  const s=r.status;
  if(s==="superseded"||(s==="closed"&&r.kind!=="task"))return [];
  if(["observation","document_section","transcript","deviation","event","schedule"].includes(r.kind))return ["verified","disputed","rejected",...(r.kind==="deviation"?["resolved"]:[])].filter(v=>v!==s);
  if(r.kind==="contradiction")return s==="resolved"?[]:["resolved"];
  if(r.kind==="task")return admin?["open","in_progress","closed"].filter(v=>v!==s):[];
  if(["claim","report"].includes(r.kind)){
    if(s==="submitted_for_approval")return admin?["approved","rejected"]:[];
    if(s==="approved")return r.kind==="claim"?["issued_externally","closed","draft"]:["closed","draft"];
    if(s==="rejected")return ["draft"];
    if(s==="issued_externally")return ["closed"];
    if(s==="ready_for_review")return ["submitted_for_approval","needs_information","draft"];
    return ["draft","needs_information","ready_for_review","submitted_for_approval"].filter(v=>v!==s);
  }return [];
}
export function RecordDetail({site,id,user,open,close,revision,refresh,readOnly=false}:{readOnly?:boolean;site:Site;id:number;user:User;open:OpenRecord;close:()=>void;revision:number;refresh:()=>void}) {
  const scope=apiPath(site),entry=useData<Item>(scope+"/records/"+id,revision),r=entry.value;
  const [mode,setMode]=useState(""),a=useAction();const data=r?.data||{},file="/api"+scope+"/files/"+id,children=useData<Item[]>(r?.kind==="document"?scope+"/records?kind=document_section":null,revision);
  const checklist=Array.isArray(data.checklist)?data.checklist as Check[]:[],refs=ids(data.evidence_ids),related=["source_id","transcript_id","original_transcript_id","previous_id","original_id","deviation_id"].filter(k=>typeof data[k]==="number"),meta=["filename","category","page","section","date","from","version","language","due_date","assignee_id","section_count","report_type","message"].filter(k=>data[k]!=null);
  return <Modal title={r?r.title:"Project record #"+id} close={close} wide><Notice error={a.error||entry.error}/>{r?<div className="stack">
  <div className="recordMeta"><Badge value={r.status}/><span>{human(r.kind)} #{id}</span><span>{site.name}</span><span>{datestr(r.created_at)}</span></div>
  {r.body&&<RichText text={r.body} open={open}/>}
  {meta.length>0&&<dl className="metaGrid">{meta.map(k=><div key={k}><dt>{human(k)}</dt><dd>{String(data[k])}</dd></div>)}</dl>}
  {data.facts&&typeof data.facts==="object"?<section><h3>Extracted facts</h3><dl className="metaGrid">{Object.entries(data.facts).map(([k,v])=><div key={k}><dt>{human(k)}</dt><dd>{String(v)}</dd></div>)}</dl></section>:null}
  {related.length>0&&<div className="actions">{related.map(k=><button key={k} onClick={()=>open(Number(data[k]))}>{human(k.replace(/_id$/,""))} #{String(data[k])}</button>)}</div>}
  {r.kind==="document"&&children.value?.some(x=>x.data.source_id===id)&&<section><h3>Extracted sections</h3><div className="cites">{children.value.filter(x=>x.data.source_id===id).map(x=><button key={x.id} className="cite" onClick={()=>open(x.id)}>{String(x.data.section??x.title)}</button>)}</div></section>}
  {refs.length>0&&<section><h3>Supporting evidence</h3><Cites refs={refs} open={open}/></section>}
  {ids(data.photo_ids).length>0&&<section><h3>Attached evidence photos</h3><Cites refs={data.photo_ids} open={open}/></section>}
  {Array.isArray(data.segments)&&<details><summary>Transcript timestamps</summary>{(data.segments as {start:number;end:number;text:string}[]).map((s,i)=><p key={i}>{s.start.toFixed(1)}–{s.end.toFixed(1)} s · {s.text}</p>)}</details>}
  {checklist.length>0&&<section><h3>Claim readiness</h3><div className="tableScroll"><table><thead><tr><th>Information</th><th>Readiness</th><th>Sources</th></tr></thead><tbody>{checklist.map(c=><tr key={c.item}><td>{c.item}</td><td><Badge value={c.status}/></td><td><Cites refs={c.evidence_ids} open={open}/></td></tr>)}</tbody></table></div></section>}
  {["history","versions","resolution_history","review_history"].filter(k=>Array.isArray(data[k])&&(data[k] as unknown[]).length).map(k=><details key={k}><summary>{human(k)}</summary>{(data[k] as History[]).map((h,i)=><div key={i} className="history"><strong>{h.title||human(h.status)||"Revision"} {h.version||""}</strong><small>{h.at||h.created_at||""}</small><p>{h.reason||h.body||JSON.stringify(h)}</p></div>)}</details>)}
  {!readOnly&&r.kind==="audio"&&<audio controls preload="metadata" src={file}/>}
  <div className="actions">{(!readOnly||r.kind==="document"&&r.title.toLowerCase().endsWith(".pdf"))&&["audio","photo","document"].includes(r.kind)&&<a className="btn" href={file} download><Download size={15}/>Download original</a>}
  {r.kind==="report"&&<a className="btn" href={"/api"+scope+"/reports/"+id+"/pdf"} target="_blank" rel="noreferrer"><Download size={15}/>Export PDF</a>}
  {!readOnly&&r.kind==="audio"&&!data.transcript_id&&<button disabled={a.busy} onClick={()=>a.run(async()=>{const result=await api<Item>(scope+"/audio/"+id+"/transcribe","POST");refresh();open(result.id);})}>{a.busy?"Transcribing…":"Transcribe audio"}</button>}
  {!readOnly&&r.kind==="transcript"&&r.status!=="superseded"&&<button onClick={()=>setMode("correct")}>Correct transcript</button>}
  {!readOnly&&["claim","report"].includes(r.kind)&&["draft","rejected","needs_information","ready_for_review"].includes(r.status)&&<button onClick={()=>setMode("edit")}>Edit draft</button>}
  {(!readOnly||r.kind==="task"||["claim","report"].includes(r.kind)&&r.status==="submitted_for_approval")&&transitions(r,user.role==="COMPANY_ADMIN").length>0&&<button onClick={()=>setMode("review")}>Update status</button>}</div>
  {mode&&<form className="subForm" key={mode} onSubmit={e=>{const f=formData(e);void a.run(async()=>{if(mode==="correct"){const next=await api<Item>(scope+"/transcripts/"+id+"/correct","POST",{text:val(f,"body")});refresh();open(next.id);return;}
  const payload=mode==="edit"?{status:"draft",body:val(f,"body"),title:val(f,"title")}:{status:val(f,"status"),reason:val(f,"reason"),confirm_issued:f.has("issued")};await api(scope+"/records/"+id+"/review","POST",{...payload,version:(r.kind==="task"?r.data.review_version:r.data.version)||1});setMode("");refresh();});}}>
  {mode==="review"?<ReviewFields r={r} admin={user.role==="COMPANY_ADMIN"}/>:<>{mode==="edit"&&<Field label="Draft title"><input name="title" defaultValue={r.title} required/></Field>}<Field label={mode==="edit"?"Draft text":"Corrected transcript"}><textarea name="body" rows={8} required defaultValue={r.body}/></Field></>}<div className="actions"><button className="primary" disabled={a.busy}>Save {mode==="review"?"decision":"revision"}</button><button type="button" onClick={()=>setMode("")}>Cancel</button></div></form>}</div>:!entry.error&&<p>Loading record…</p>}</Modal>;
}
function ReviewFields({r,admin}:{r:Item;admin:boolean}) {const options=transitions(r,admin),[status,setStatus]=useState(options[0]);return <><Field label="New status"><select name="status" value={status} onChange={e=>setStatus(e.target.value)}>{options.map(s=><option key={s} value={s}>{human(s)}</option>)}</select></Field><Field label="Decision or resolution notes"><textarea name="reason" required/></Field>{status==="issued_externally"&&<label className="check"><input type="checkbox" required name="issued"/>I have issued this document externally.</label>}</>;}
type Chat={question:string;answer:string;evidence_ids:number[];agent:string;provider_status:string};
export function Assistant({site,open,refresh,readOnly=false}:{readOnly?:boolean;site:Site;open:OpenRecord;refresh:()=>void}) {
  const scope=apiPath(site),[rev,setRev]=useState(0),[q,setQ]=useState(""),[compose,setCompose]=useState<Composer|null>(null),[defaults,setDefaults]=useState<{kind:string;date:string}|undefined>(),a=useAction(),chat=useData<Chat[]>(scope+"/assistant",rev),records=useData<Item[]>(compose?scope+"/records":null,rev);
  return <section className="surface chat"><header className="surfaceHead"><h2>Site conversation</h2>{!readOnly&&<div className="actions"><button onClick={()=>setCompose("audio")}><Mic size={15}/>Audio</button><button onClick={()=>setCompose("document")}><Paperclip size={15}/>Document</button><button onClick={()=>{setDefaults(undefined);setCompose("report");}}>Report</button></div>}</header>
  <div className="chatHistory">{chat.value?.length?chat.value.map((m,i)=><article key={i}><strong className="question">{m.question}</strong><span className="assistantMark"><MessageSquare size={15}/>SitePilot AI</span><RichText text={m.answer} open={open}/><Cites refs={m.evidence_ids} open={open}/><small>{human(m.agent)} · {human(m.provider_status)}</small></article>):<Empty title={chat.value?"Ask about this site":"Loading conversation…"} detail="Find source evidence, open actions, project risks and performance decisions."/>}</div>
  <form className="chatForm" onSubmit={e=>{e.preventDefault();void a.run(async()=>{const result=await api<{action?:{type:string;kind:string;date:string}}>(scope+"/assistant","POST",{question:q,date:today()});if(result.action?.type==="compose_report"){setDefaults(result.action);setCompose("report");}setQ("");setRev(x=>x+1);refresh();});}}><Field label="Your question"><textarea value={q} onChange={e=>setQ(e.target.value)} required placeholder="Which issues need follow-up?" rows={2}/></Field><button className="primary" disabled={a.busy||!q.trim()}><Send size={15}/>{a.busy?"Searching…":"Ask SitePilot"}</button><Notice error={a.error||chat.error}/></form>
  {compose&&<Capture reportDefaults={defaults} mode={compose} site={site} records={records.value||[]} close={()=>setCompose(null)} done={r=>{setCompose(null);refresh();open(r.id);}}/>}</section>;
}
