"use client";
import { useState, useRef, useEffect } from "react";
import { Mic, Square } from "lucide-react";
import { api, apiPath, Field, formData, Modal, Notice, today, useAction, useData, val, type Assignment, type Item, type Site } from "./shared";
export type Composer = "observation"|"document"|"audio"|"report"|"claim"|"task";
export const names:Record<Composer,string>={observation:"Add observation",document:"Upload document",audio:"Capture audio",report:"Generate report",claim:"Prepare notice",task:"Create task"};
async function upload(site:Site,file:File,kind:string,category:string) {
  const data=new FormData();data.append("file",file);data.append("kind",kind);data.append("category",category);
  return api<Item>(apiPath(site)+"/uploads","POST",data);
}
function Recorder({onFile}:{onFile:(f:File)=>void}) {
  const active=useRef<MediaRecorder|null>(null),stream=useRef<MediaStream|null>(null),mounted=useRef(false);
  const [recording,setRecording]=useState(false),a=useAction();
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;if(active.current?.state==="recording")active.current.stop();stream.current?.getTracks().forEach(t=>t.stop());};},[]);
  const start=async()=>{
    if(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder==="undefined")throw new Error("Microphone recording is unavailable. Choose an audio file.");
    const tracks=await navigator.mediaDevices.getUserMedia({audio:true});if(!mounted.current){tracks.getTracks().forEach(t=>t.stop());return;}stream.current=tracks;
    try{const rec=new MediaRecorder(tracks),chunks:Blob[]=[];active.current=rec;rec.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
    rec.onstop=()=>{tracks.getTracks().forEach(t=>t.stop());if(!mounted.current)return;setRecording(false);const type=rec.mimeType||"audio/webm";onFile(new File(chunks,"Site recording "+Date.now()+(type.includes("mp4")?".m4a":type.includes("ogg")?".ogg":".webm"),{type}));};rec.start();setRecording(true);}catch(e){tracks.getTracks().forEach(t=>t.stop());throw e;}
  };
  return <><button type="button" disabled={a.busy} onClick={()=>recording?active.current?.stop():a.run(start)}>{recording?<Square size={15}/>:<Mic size={16}/>} {recording?"Stop recording":"Record with microphone"}</button><Notice error={a.error}/></>;
}
export function Capture({mode,site,records,close,done,reportDefaults}:{reportDefaults?:{kind:string;date:string};mode:Composer;site:Site;records:Item[];close:()=>void;done:(r:Item)=>void}) {
  const [audio,setAudio]=useState<File|null>(null),[kind,setKind]=useState(reportDefaults?.kind||"daily"),[photos,setPhotos]=useState<File[]>([]),[stage,setStage]=useState("");
  const persisted=useRef(new Map<File,number>()),a=useAction(),scope=apiPath(site),assignments=useData<Assignment[]>(mode==="task"?scope+"/assignments":null);
  return <Modal title={names[mode]} close={()=>{if(!a.busy)close();}}><form onSubmit={e=>{const f=formData(e);void a.run(async()=>{let result:Item;
    if(mode==="observation"){const extra:Record<string,unknown>={};for(const k of ["title","activity","event_date","planned_date","actual_date","responsible_party"])if(val(f,k))extra[k]=val(f,k);if(val(f,"delay_days"))extra.delay_days=Number(val(f,"delay_days"));result=await api<Item>(scope+"/observations","POST",{text:val(f,"text"),...extra});}
    else if(mode==="audio"){if(!audio)throw new Error("Record or choose an audio file.");result=await upload(site,audio,"audio","site_observation");}
    else if(mode==="document"){const file=f.get("file");if(!(file instanceof File)||!file.size)throw new Error("Choose a project document.");result=await upload(site,file,"document",val(f,"category"));}
    else if(mode==="report"){const photo_ids:number[]=[];if(kind!=="weekly"){if(photos.length<2)throw new Error("Attach at least two project photos.");for(const [i,p] of photos.entries()){setStage("Attaching photo "+(i+1)+"…");let id=persisted.current.get(p);if(!id){id=(await upload(site,p,"photo","report_attachment")).id;persisted.current.set(p,id);}photo_ids.push(id);}}setStage("Preparing report…");result=await api<Item>(scope+"/reports","POST",{kind,date:val(f,"date"),photo_ids});}
    else if(mode==="claim"){result=await api<Item>(scope+"/claims","POST",{deviation_id:Number(val(f,"deviation_id")),type:val(f,"type")});}
    else {result=await api<Item>(scope+"/tasks","POST",{title:val(f,"title"),body:val(f,"body"),assignee_id:Number(val(f,"assignee_id"))||null,due_date:val(f,"due_date")||null,evidence_ids:f.getAll("evidence_ids").map(Number)});}
    done(result);
  });}}>
  {mode==="observation"&&<><Field label="Site observation"><textarea name="text" required rows={5} placeholder="What happened on site?"/></Field><Field label="Title (optional)"><input name="title"/></Field><details><summary>Reported activity and dates</summary><div className="stack"><Field label="Activity"><input name="activity"/></Field><div className="two">{[["event_date","Event date"],["planned_date","Planned date"],["actual_date","Actual date"]].map(([n,l])=><Field key={n} label={l}><input name={n} type="date"/></Field>)}<Field label="Reported delay (days)"><input type="number" name="delay_days" min={0}/></Field></div><Field label="Reported responsible party"><input name="responsible_party"/></Field></div></details></>}
  {mode==="document"&&<><Field label="Document category"><select name="category">{["schedule","contract","correspondence","meeting_minutes","delivery","site_diary","cost","other"].map(c=><option key={c} value={c}>{c.replaceAll("_"," ")}</option>)}</select></Field><Field label="Project document" hint="PDF, Word, Excel, CSV or plain text."><input type="file" name="file" accept=".pdf,.docx,.xlsx,.csv,.txt" required/></Field></>}
  {mode==="audio"&&<><Recorder onFile={setAudio}/><Field label="Or choose audio"><input type="file" accept="audio/*,.m4a,.mp4,.webm" onChange={e=>{if(e.target.files?.[0])setAudio(e.target.files[0]);}}/></Field>{audio&&<small>Selected · {audio.name}</small>}</>}
  {mode==="report"&&<><Field label="Report type"><select value={kind} onChange={e=>setKind(e.target.value)}><option value="daily">Daily site report</option><option value="risk">Risk report</option><option value="weekly">Weekly progress summary</option></select></Field><Field label="Report date"><input name="date" type="date" required defaultValue={reportDefaults?.date||today()}/></Field>{kind!=="weekly"&&<Field label="Evidence photos" hint="Attach at least two distinct photos. They appear at the end of the report without image analysis."><input type="file" accept="image/jpeg,image/png" multiple required onChange={e=>setPhotos(Array.from(e.target.files||[]))}/></Field>}</>}
  {mode==="claim"&&<><Field label="Related deviation"><select required name="deviation_id" defaultValue=""><option disabled value="">Select a deviation</option>{records.filter(r=>r.kind==="deviation").map(r=><option key={r.id} value={r.id}>{r.title} · #{r.id}</option>)}</select></Field><Field label="Notice type"><select name="type">{["delay","obstruction","additional_cost","defect","other"].map(k=><option value={k} key={k}>{k.replaceAll("_"," ")}</option>)}</select></Field></>}
  {mode==="task"&&<><Field label="Task"><input name="title" required/></Field><Field label="Instructions"><textarea name="body"/></Field><div className="two"><Field label="Assignee"><select name="assignee_id"><option value="">Unassigned</option>{assignments.value?.filter(a=>a.start_date<=today()&&(!a.end_date||a.end_date>=today())).map(a=><option key={a.id} value={a.user_id}>{a.manager_name}</option>)}</select></Field><Field label="Due date"><input name="due_date" type="date"/></Field></div><Field label="Supporting evidence (optional)"><select name="evidence_ids" multiple>{records.map(r=><option key={r.id} value={r.id}>#{r.id} · {r.title}</option>)}</select></Field><Notice error={assignments.error}/></>}
  <Notice error={a.error}/><button className="primary" disabled={a.busy}>{a.busy?stage||"Saving…":mode==="audio"?"Save original audio":names[mode]}</button></form></Modal>;
}
