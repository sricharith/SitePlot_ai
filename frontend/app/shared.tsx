"use client";
import { cloneElement, isValidElement, useEffect, useId, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { CircleAlert, FileSearch, X } from "lucide-react";

export type User = { id: number; name: string; email: string; role: "COMPANY_ADMIN" | "SITE_MANAGER"; company_id: number; company_name: string };
export type Site = { id: number; name: string; description: string; status: string; progress: number | null; location: string };
export type Assignment = { id: number; site_id: number; user_id: number; manager_name: string; start_date: string; end_date?: string; responsibility?: string };
export type Item = { id: number; site_id: number; kind: string; title: string; body: string; status: string; created_at: string; data: Record<string, unknown> };
export type Panel = "Overview" | "Construction Sites" | "My Sites" | "Site Diary" | "Daily Reports" | "Schedule & Progress" | "Deviations & Risks" | "Claims & Approvals" | "Claims & Notices" | "Documents" | "Project Memory" | "Tasks" | "AI Assistant" | "My Performance" | "Performance" | "Company Settings" | "Reports";
export type OpenRecord = (id: number) => void;
export type Overview = { site_count: number; open_deviations: number; open_tasks: number; pending_approvals: number; performance: { assignment_id: number; site_id: number; site_name: string; manager_name: string; score: number }[] };
export function human(value?: string | null) {
  if (!value) return "Unknown";
  const s = value.replaceAll("_", " ");
  return s[0].toUpperCase() + s.slice(1);
}
export function datestr(value?: string | null) {
  if (!value) return "—";
  const dt = new Date(value.length === 10 ? value + "T12:00:00" : value);
  return isNaN(dt.getTime()) ? value : dt.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}
export function today() {
  const d = new Date(); return [d.getFullYear(), String(d.getMonth()+1).padStart(2,"0"), String(d.getDate()).padStart(2,"0")].join("-");
}
export function ids(value: unknown): number[] {
  return Array.isArray(value) ? [...new Set(value.filter((x): x is number => typeof x === "number"))] : [];
}
export function apiPath(site: Site) { return "/sites/" + site.id; }
export class ApiError extends Error { constructor(public status: number, message: string) { super(message); } }
export async function api<T>(path: string, method = "GET", data?: unknown): Promise<T> {
  const form = data instanceof FormData;
  let res: Response;
  try { res = await fetch("/api" + path, { method, credentials: "same-origin", cache: "no-store", headers: data && !form ? {"Content-Type":"application/json"} : undefined, body: data === undefined ? undefined : form ? data : JSON.stringify(data) }); }
  catch { throw new Error("Cannot reach the workspace. Check the connection and try again."); }
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail;
    const message = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map(x => (x.loc?.slice(1).join(".") || "Input") + " · " + x.msg).join(" / ") : "The request failed (" + res.status + ").";
    if (res.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("session-expired"));
    throw new ApiError(res.status, message);
  }
  return res.status === 204 ? undefined as T : res.json();
}
export function useData<T>(path: string | null, revision = 0) {
  const [entry, set] = useState<{path:string|null; revision:number; value?:T; error?:string}>({path:null,revision:-1});
  useEffect(() => {
    if (!path) return;
    let live=true;
    api<T>(path).then(value=>{if(live)set({path,revision,value});}).catch(e=>{if(live)set({path,revision,error:e.message});});
    return ()=>{live=false;};
  }, [path,revision]);
  return entry.path === path ? entry : {path, revision};
}
export function useAction() {
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const lock = useRef(false);
  async function run(work:()=>Promise<unknown>) {
    if(lock.current) return;
    lock.current=true; setBusy(true); setError("");
    try { await work(); } catch(e) { setError(e instanceof Error ? e.message : "The action failed."); }
    finally {lock.current=false; setBusy(false);}
  }
  return {busy,error,run};
}
export function formData(e: FormEvent<HTMLFormElement>) { e.preventDefault(); return new FormData(e.currentTarget); }
export function val(f: FormData, key:string) { return String(f.get(key) ?? "").trim(); }
export function Logo() { return <span className="brand"><img src="/icon.svg" width="32" height="32" alt=""/><span>SitePilot <b>AI</b></span></span>; }
export function Badge({value}:{value:string}) {
  value=value.toLowerCase().replaceAll(" ","_");
  const cls = ["approved","verified","resolved","closed","active","completed","processed","available"].includes(value) ? "positive" : ["rejected","disputed","overdue","unresolved","missing","failed","needs_information","requires_review"].includes(value) ? "attention" : "neutral";
  return <span className={"badge "+cls}>{human(value)}</span>;
}
export function Notice({error}:{error?:string}) { return error ? <div className="notice" role="alert"><CircleAlert size={16}/>{error}</div> : null; }
export function Empty({title,detail,children}:{title:string;detail?:string;children?:ReactNode}) {
  return <div className="empty"><div className="emptyIcon"><FileSearch size={22}/></div><h3>{title}</h3>{detail && <p>{detail}</p>}{children}</div>;
}
export function Field({label,children,hint}:{label:string;children:ReactNode;hint?:string}) {
  const id=useId();
  if(isValidElement<{id?:string;"aria-describedby"?:string}>(children)&&["input","textarea","select"].includes(String(children.type))){
    return <div className="field"><label htmlFor={id}>{label}</label>{cloneElement(children,{id,"aria-describedby":hint?id+"-hint":undefined})}{hint&&<small id={id+"-hint"}>{hint}</small>}</div>;
  }
  return <label className="field"><span>{label}</span>{children}{hint&&<small>{hint}</small>}</label>;
}
export function Modal({title,close,children,wide=false}:{title:string;close:()=>void;children:ReactNode;wide?:boolean}) {
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{ const d=ref.current; d?.showModal(); return ()=>d?.close(); },[]);
  return <dialog ref={ref} onCancel={e=>{e.preventDefault();close();}} className={wide?"wide":""} aria-label={title}><div className="modalHead"><h2>{title}</h2><button type="button" className="iconBtn" aria-label="Close dialog" onClick={close}><X size={19}/></button></div><div className="modalBody">{children}</div></dialog>;
}
export function Cites({refs,open}:{refs:unknown;open:OpenRecord}) {
  return <span className="cites">{ids(refs).map(id=><button type="button" className="cite" key={id} onClick={()=>open(id)}>Source #{id}</button>)}</span>;
}
export function RichText({text,open}:{text:string;open:OpenRecord}) {
  return <div className="prose">{text.split(/(\[#\d+\])/g).map((part,i)=>/^\[#\d+\]$/.test(part) ? <button key={i} className="cite" onClick={()=>open(Number(part.slice(2,-1)))}>{part}</button> : part)}</div>;
}
