"use client";
import { useEffect, useState } from "react";
import { Activity, BookOpen, Boxes, Building2, CalendarDays, ChartNoAxesColumn, ChevronRight, ChevronsUpDown, ClipboardCheck, ClipboardList, FileArchive, FileText, FolderSearch, Gauge, HardHat, LayoutDashboard, ListChecks, LogOut, Menu, MessageSquare, PanelLeftClose, Settings, ShieldAlert, Workflow } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import AuthScreen from "./auth-screen";
import PDFDocuments from "./admin-review";
import { api, ApiError, Badge, Empty, Logo, Notice, useAction, useData, type Item, type Overview, type Panel, type Site, type User } from "./shared";
import { SiteList, SettingsPanel, OverviewPanel } from "./organization";
import { Assistant, RecordsPanel, RecordDetail } from "./workspace";
import Performance from "./performance";
import CompanyAssistant from "./company-assistant";

const icons: Record<Panel,LucideIcon>={"Overview":LayoutDashboard,"Construction Sites":Building2,"My Sites":Building2,"Site Diary":BookOpen,"Daily Reports":CalendarDays,"Schedule & Progress":ChartNoAxesColumn,"Deviations & Risks":ShieldAlert,"Claims & Approvals":ClipboardCheck,"Claims & Notices":ClipboardCheck,"Documents":FileArchive,"Project Memory":FolderSearch,"Tasks":ListChecks,"AI Assistant":MessageSquare,"My Performance":Gauge,"Performance":Gauge,"Company Settings":Settings,"Reports":FileText};
const adminNav:Panel[]=["Overview","Construction Sites","Deviations & Risks","Claims & Approvals","Reports","AI Assistant","Company Settings"];
const managerNav:Panel[]=["Overview","My Sites","Site Diary","Daily Reports","Schedule & Progress","Deviations & Risks","Claims & Notices","Documents","Tasks","AI Assistant","My Performance"];
const sitePanels:Panel[]=["Site Diary","Documents","Schedule & Progress","Project Memory","Tasks","Deviations & Risks","Reports","Claims & Notices","Performance","AI Assistant"];
export default function Home() {
  const [user,setUser]=useState<User|null|undefined>(undefined),[error,setError]=useState(""),[attempt,retry]=useState(0);
  useEffect(()=>{let live=true;setError("");api<User>("/auth/me").then(u=>{if(live)setUser(u);}).catch(e=>{if(!live)return;if(e instanceof ApiError && e.status===401)setUser(null);else setError(e.message);});return ()=>{live=false;};},[attempt]);
  useEffect(()=>{const fn=()=>setUser(null);window.addEventListener("session-expired",fn);return()=>window.removeEventListener("session-expired",fn);},[]);
  if(error) return <main className="boot"><Logo/><h1>Workspace unavailable</h1><Notice error={error}/><button onClick={()=>retry(attempt+1)}>Try again</button></main>;
  if(user===undefined)return <main className="boot"><Logo/><p>Opening your workspace…</p></main>;
  if(!user)return <AuthScreen onUser={setUser}/>;
  return <Workspace key={user.id} user={user} logout={()=>setUser(null)}/>;
}
function Workspace({user,logout}:{user:User;logout:()=>void}) {
  const [revision,setRevision]=useState(0),[panel,setPanel]=useState<Panel>("Overview"),[chosen,setChosen]=useState<number|null>(null),[recordStack,setStack]=useState<number[]>([]),[mobile,setMobile]=useState(false);
  const sites=useData<Site[]>("/sites",revision),overview=useData<Overview>("/overview",revision);
  const admin=user.role==="COMPANY_ADMIN", nav=admin?adminNav:managerNav, action=useAction();
  const ended=overview.value?.performance.find(a=>a.site_id===chosen&&!sites.value?.some(s=>s.id===a.site_id));
  const historical=panel==="My Performance"&&!!ended;
  const site=historical?undefined:sites.value?.find(s=>s.id===chosen) ?? sites.value?.[0];
  const scope=site?"/sites/"+site.id:"";
  const records=useData<Item[]>(scope?scope+"/records":null,revision);
  const refresh=()=>setRevision(x=>x+1);
  const go=(p:Panel)=>{setPanel(p);setStack([]);setMobile(false);};
  const pick=(id:number)=>{setChosen(id);setStack([]);};
  const open=(id:number)=>setStack(stack=>stack.at(-1)===id?stack:[...stack,id]);
  const sitesPanel=panel==="My Sites"||panel==="Construction Sites";
  const perSite=!["Overview","Company Settings","My Sites","Construction Sites"].includes(panel);
  const Icon=icons[panel];
  const title=panel==="Overview"?(admin?"Company overview":"Workspace overview"):panel;
  const paneError=sites.error||overview.error||(perSite?records.error:"");
  return <div className="shell">
    {mobile&&<button className="scrim" aria-label="Close navigation" onClick={()=>setMobile(false)}/>}
    <aside className={"sidebar "+(mobile?"shown":"")}><div className="sideBrand"><Logo/><button className="iconBtn mobileOnly" aria-label="Close navigation" onClick={()=>setMobile(false)}><PanelLeftClose size={18}/></button></div>
      <div className="companyChip"><span className="companyIcon"><Building2 size={19}/></span><div><strong>{user.company_name}</strong><small>{admin?"Company administration":"Site management"}</small></div></div>
      <span className="navLabel">Workspace</span><nav aria-label="Main navigation">{nav.map(p=>{const I=icons[p];return <button className={p===panel?"navActive":""} aria-current={p===panel?"page":undefined} onClick={()=>go(p)} key={p}><I size={18}/>{p}</button>;})}</nav>
      <div className="sideFoot"><div className="avatar">{user.name.split(" ").slice(0,2).map(s=>s[0]).join("").toUpperCase()}</div><div><strong>{user.name}</strong><small>{admin?"Company admin":"Site manager"}</small></div><button title="Sign out" aria-label="Sign out" className="iconBtn" disabled={action.busy} onClick={()=>action.run(async()=>{await api("/auth/logout","POST");logout();})}><LogOut size={17}/></button></div>
    </aside>
    <main className="main"><header className="topbar"><button className="iconBtn mobileOnly" aria-label="Open navigation" onClick={()=>setMobile(true)}><Menu size={20}/></button><span className="crumb"><Boxes size={16}/> Workspace <ChevronRight size={13}/><strong>{panel}</strong></span>
      {Boolean(sites.value?.length)&&<label className="siteSwitch"><HardHat size={16}/><select aria-label="Active construction site" value={site?.id??""} onChange={e=>pick(Number(e.target.value))}>{sites.value?.map(s=><option value={s.id} key={s.id}>{s.name}</option>)}</select><ChevronsUpDown size={14}/></label>}</header>
    <div className="content"><div className="pageHead"><div><div className="sectionTag"><Icon size={15}/>{perSite?site?.name||"Site workspace":user.company_name}</div><h1>{title}</h1></div>{perSite&&site&&<Badge value={site.status}/>}</div>
    <Notice error={action.error||paneError}/>{paneError&&<button onClick={refresh}>Retry loading</button>}
    {panel==="Overview"&&<OverviewPanel overview={overview.value} sites={sites.value} admin={admin} go={go} select={pick}/>}
    {panel==="Overview"&&admin&&<div className="companyAssistant"><CompanyAssistant open={(sid,id)=>{setChosen(sid);setStack([id]);}}/></div>}
    {historical&&ended&&<Performance historical site={{id:ended.site_id,name:ended.site_name}} admin={false} revision={revision} refresh={refresh} records={[]} open={open}/>}
    {sitesPanel&&<SiteList admin={admin} sites={sites.value} rev={revision} select={id=>{pick(id);go("Site Diary");}} refresh={refresh}/>}
    {panel==="Company Settings"&&admin&&<SettingsPanel rev={revision} refresh={refresh} sites={sites.value||[]}/>}
    {perSite&&site&&<div key={site.id}>
      <div className="workspaceTabs" aria-label="Site tools">{sitePanels.map(p=>{const label=p==="Performance"&&!admin?"My Performance":p==="Reports"&&!admin?"Daily Reports":p==="Claims & Notices"&&admin?"Claims & Approvals":p;return <button className={label===panel?"selected":""} key={p} onClick={()=>go(label as Panel)}>{label==="Schedule & Progress"?"Schedule":label==="Claims & Approvals"||label==="Claims & Notices"?"Claims":label==="Deviations & Risks"?"Risks":label}</button>;})}</div>
      {admin&&(panel==="Documents"||panel==="Reports")?<PDFDocuments site={site} reports={panel==="Reports"}/>:panel==="AI Assistant"?<Assistant readOnly={admin} key={scope} site={site} open={open} refresh={refresh}/>:panel==="Performance"||panel==="My Performance"?<Performance site={site} admin={admin} revision={revision} refresh={refresh} records={records.value||[]} open={open}/>:<RecordsPanel key={panel} panel={panel} site={site} user={user} records={records.value} refresh={refresh} open={open}/>}
    </div>}
    {perSite&&!site&&!historical&&!sites.error&&(sites.value?<Empty title="No accessible sites" detail={admin?"Create a construction site to open its workspace.":"Your company administrator can assign you to a construction site."}>{admin&&<button onClick={()=>go("Construction Sites")}>Manage sites</button>}</Empty>:<p className="loading">Loading sites…</p>)}
    </div></main>{site&&recordStack.length>0&&<RecordDetail readOnly={admin} key={site.id+"-"+recordStack.at(-1)} site={site} id={recordStack.at(-1)!} user={user} open={open} close={()=>setStack(s=>s.slice(0,-1))} revision={revision} refresh={refresh}/>}
  </div>;
}
