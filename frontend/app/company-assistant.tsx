"use client";
import { useState } from "react";
import { api, Cites, Field, formData, Notice, RichText, today, useAction, val } from "./shared";
type Result={answer:string;results:{site_id:number;site_name:string;answer:string;evidence_ids:number[]}[]};
export default function CompanyAssistant({open}:{open:(site:number,id:number)=>void}){
  const [result,setResult]=useState<Result|null>(null),a=useAction();
  return <section className="surface"><div className="surfaceHead"><h2>Company assistant</h2></div><form className="inset" onSubmit={e=>{const f=formData(e);void a.run(async()=>setResult(await api<Result>("/company/assistant","POST",{question:val(f,"question"),date:today()})));}}><Field label="Question across company sites"><textarea name="question" required maxLength={2000} placeholder="Which sites have unresolved deviations?" rows={2}/></Field><button disabled={a.busy}>{a.busy?"Retrieving evidence…":"Ask across sites"}</button><Notice error={a.error}/></form>{result&&<div className="inset stack">{result.results.length?result.results.map(s=><div key={s.site_id}><h3>{s.site_name}</h3><RichText text={s.answer} open={id=>open(s.site_id,id)}/><Cites refs={s.evidence_ids} open={id=>open(s.site_id,id)}/></div>):<p>{result.answer}</p>}</div>}</section>;
}
