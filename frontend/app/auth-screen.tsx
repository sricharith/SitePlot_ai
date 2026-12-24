"use client";
import { useState } from "react";
import { Building2, FileCheck2, Layers3, MapPinned, Eye, EyeOff } from "lucide-react";
import { api, Field, Logo, Notice, useAction, type User, formData, val } from "./shared";

export default function AuthScreen({onUser}:{onUser:(u:User)=>void}) {
  const [show,setShow]=useState(false);
  const action=useAction();
  return <div className="authShell">
    <section className="authMain"><header><Logo/></header><div className="authForm">
      <div className="authSymbol"><Building2 size={24}/></div>
      <h1>Welcome back</h1>
      <p>Sign in to your construction workspace.</p>
      <form onSubmit={e=>{const f=formData(e); void action.run(async()=>onUser(await api<User>("/auth/login","POST",{email:val(f,"email"),password:f.get("password")})));}}>
        <Field label="Work email"><input name="email" required type="email" autoComplete="username" placeholder="you@company.com"/></Field>
        <Field label="Password"><span className="pass"><input name="password" aria-label="Password" required type={show?"text":"password"} autoComplete="current-password"/><button type="button" aria-label={show?"Hide password":"Show password"} onClick={()=>setShow(!show)}>{show?<EyeOff size={17}/>:<Eye size={17}/>}</button></span></Field>
        <Notice error={action.error}/><button className="primary" disabled={action.busy}>{action.busy?"Signing in…":"Sign in"}</button>
      </form>
    </div><footer>SitePilot AI · Construction operations</footer></section>
    <aside className="authAside"><div className="drawing" aria-hidden="true"><i/><i/><i/><i/><i/></div><div className="asideText"><MapPinned size={29}/><h2>Project evidence,<br/>in one place.</h2><p>Connect daily site observations with schedules, source records and the decisions that follow.</p><div className="asideLine"><Layers3 size={18}/> Site documentation</div><div className="asideLine"><FileCheck2 size={18}/> Evidence and approvals</div></div></aside>
  </div>;
}
