import React, {useState, useRef, useEffect} from 'react'

const MODELS = [
  {id:'ergo', name:'Amazon Ergo-1.0', vendor:'Amazon', color:'#ff9900', elo:1612, w:41, l:19, ctx:'1M'},
  {id:'opus', name:'Claude Opus 5.5', vendor:'Anthropic', color:'#d97757', elo:1655, w:47, l:14, ctx:'500K'},
  {id:'sonnet', name:'Claude Sonnet 5.5', vendor:'Anthropic', color:'#e8a87c', elo:1588, w:38, l:22, ctx:'500K'},
  {id:'nova', name:'Amazon Nova Premier', vendor:'Amazon', color:'#4fc3f7', elo:1471, w:25, l:31, ctx:'1M'},
  {id:'llama', name:'Llama 4 Maverick', vendor:'Meta', color:'#7c8cff', elo:1433, w:22, l:30, ctx:'1M'},
]
const TASKS0 = [
  {id:'t1', name:'Fix the failing pagination test', type:'Coding', tools:'files, shell, python', check:'pytest -q', diff:'Medium'},
  {id:'t2', name:'Write a CSV de-duplication CLI', type:'Coding', tools:'files, shell, python', check:'pytest tests/', diff:'Easy'},
  {id:'t3', name:'Refactor a 400-line function', type:'Coding', tools:'files, shell', check:'pytest + ruff', diff:'Hard'},
  {id:'t4', name:'Summarize a 40-page incident report', type:'Agentic', tools:'files', check:'rubric only', diff:'Easy'},
  {id:'t5', name:'Plan a zero-downtime DB migration', type:'Agentic', tools:'files, python', check:'rubric only', diff:'Hard'},
]
const HISTORY0 = [
  {id:'m-0231', task:'Fix the failing pagination test', a:'Amazon Ergo-1.0', b:'Claude Opus 5.5', win:'A', when:'12m ago', kpi:'31-24'},
  {id:'m-0230', task:'Write a CSV de-duplication CLI', a:'Claude Sonnet 5.5', b:'Amazon Nova Premier', win:'A', when:'1h ago', kpi:'28-19'},
  {id:'m-0229', task:'Refactor a 400-line function', a:'Llama 4 Maverick', b:'Amazon Ergo-1.0', win:'B', when:'2h ago', kpi:'17-33'},
  {id:'m-0228', task:'Plan a zero-downtime DB migration', a:'Claude Opus 5.5', b:'Claude Sonnet 5.5', win:'A', when:'3h ago', kpi:'35-22'},
  {id:'m-0227', task:'Summarize a 40-page incident report', a:'Amazon Nova Premier', b:'Llama 4 Maverick', win:'A', when:'5h ago', kpi:'29-26'},
]

function Mech({color, flip, hit, ko}){
  return (
    <svg viewBox="0 0 200 200" className={'mech '+(hit?'shake':'')} style={{transform:flip?'scaleX(-1)':'none',opacity:ko?.35:1,filter:ko?'grayscale(1)':'drop-shadow(0 0 10px '+color+'66)'}}>
      <rect x="70" y="22" width="60" height="42" rx="6" fill="#2b323b" stroke={color} strokeWidth="3"/>
      <rect x="82" y="36" width="36" height="9" fill={color}/>
      <rect x="50" y="68" width="100" height="62" rx="8" fill="#232930" stroke={color} strokeWidth="3"/>
      <circle cx="100" cy="99" r="14" fill="none" stroke={color} strokeWidth="3"/><circle cx="100" cy="99" r="5" fill={color}/>
      <rect x="18" y="70" width="28" height="22" fill="#2b323b" stroke={color} strokeWidth="3"/>
      <rect x="154" y="70" width="28" height="22" fill="#2b323b" stroke={color} strokeWidth="3"/>
      <polygon points="8,96 40,96 24,128" fill="#8a96a5" stroke="#cdd6df"/>
      <polygon points="160,96 192,96 176,128" fill="#8a96a5" stroke="#cdd6df"/>
      <rect x="60" y="134" width="30" height="50" fill="#2b323b" stroke={color} strokeWidth="3"/>
      <rect x="110" y="134" width="30" height="50" fill="#2b323b" stroke={color} strokeWidth="3"/>
      <rect x="54" y="184" width="42" height="10" fill="#111" stroke={color} strokeWidth="2"/>
      <rect x="104" y="184" width="42" height="10" fill="#111" stroke={color} strokeWidth="2"/>
    </svg>
  )
}

function Bar({label, val, max, cls, fmt}){
  return (<div className={cls}>
    <div className="barlbl"><span>{label}</span><span>{fmt?fmt(val):val}</span></div>
    <div className={'bar '+(cls||'')}><i style={{width:Math.min(100,(val/max)*100)+'%'}}/></div>
  </div>)
}

function Arena({tasks, onGoTasks}){
  const [taskId, setTaskId] = useState(tasks[0].id)
  const [a, setA] = useState('ergo'); const [b, setB] = useState('opus'); const [judge, setJudge] = useState('opus')
  const [phase, setPhase] = useState('idle') // idle | fighting | judging | done
  const [sa, setSa] = useState(null); const [sb, setSb] = useState(null)
  const [log, setLog] = useState([]); const [verdict, setVerdict] = useState(null)
  const [hitA, setHitA] = useState(false); const [hitB, setHitB] = useState(false)
  const timer = useRef(null); const feedRef = useRef(null)
  const task = tasks.find(t=>t.id===taskId)
  const ma = MODELS.find(m=>m.id===a), mb = MODELS.find(m=>m.id===b)
  useEffect(()=>()=>clearInterval(timer.current),[])
  useEffect(()=>{ if(feedRef.current) feedRef.current.scrollTop = feedRef.current.scrollHeight },[log])

  const ACTIONS = ['read_file src/api.py','run_shell pytest -q','python repro.py','edit_file src/pager.py','run_shell ruff check','read_file tests/test_pager.py','edit_file tests/conftest.py','run_shell pytest -q -x']
  function start(){
    if(a===b) return
    const init = {turns:0, tools:0, tokens:0, cost:0, prog:0, errs:0}
    let A={...init}, B={...init}, t=0
    setSa(A); setSb(B); setVerdict(null); setPhase('fighting')
    setLog([{c:'s',t:`MATCH m-0232 SCHEDULED :: "${task.name}"`},{c:'s',t:'step-functions: spawning 2 Fargate tasks (identical Strands harness, same tools, same limits)'},{c:'s',t:'prepare-match: workspace seeded, limits: 40 turns / 15 min / 200k tokens'}])
    timer.current = setInterval(()=>{
      t++
      const stepA = Math.random()<.9, stepB = Math.random()<.9
      const fa = Math.random()*4+(ma.elo-1500)/80, fb = Math.random()*4+(mb.elo-1500)/80
      if(stepA){A={...A,turns:A.turns+1,tools:A.tools+(Math.random()<.8?1:0),tokens:A.tokens+Math.round(Math.random()*2200+900),cost:A.cost+Math.random()*.012,prog:Math.min(100,A.prog+Math.max(1.5,fa)*1.5),errs:A.errs+(Math.random()<.12?1:0)};setHitA(true);setTimeout(()=>setHitA(false),250)}
      if(stepB){B={...B,turns:B.turns+1,tools:B.tools+(Math.random()<.8?1:0),tokens:B.tokens+Math.round(Math.random()*2200+900),cost:B.cost+Math.random()*.012,prog:Math.min(100,B.prog+Math.max(1.5,fb)*1.5),errs:B.errs+(Math.random()<.12?1:0)};setHitB(true);setTimeout(()=>setHitB(false),250)}
      setSa(A); setSb(B)
      setLog(l=>[...l,
        stepA&&{c:'a',t:`[A ${ma.name}] turn ${A.turns} -> ${ACTIONS[Math.floor(Math.random()*ACTIONS.length)]}`},
        stepB&&{c:'b',t:`[B ${mb.name}] turn ${B.turns} -> ${ACTIONS[Math.floor(Math.random()*ACTIONS.length)]}`},
      ].filter(Boolean))
      if(A.prog>=100||B.prog>=100||t>40){
        clearInterval(timer.current)
        setLog(l=>[...l,{c:'s',t:`runner exit :: A finished in ${A.turns} turns, B finished in ${B.turns} turns`},{c:'j',t:`judge: anonymizing -> "Contestant X" / "Contestant Y" (order randomized: ${Math.random()<.5?'X=A,Y=B':'X=B,Y=A'})`}])
        setPhase('judging')
        setTimeout(()=>finish(A,B),2200)
      }
    },420)
  }
  function finish(A,B){
    const kpiA = Math.round(60 - A.turns*.6 - A.tools*.15 - A.errs*1.5 + (ma.elo-1500)/12 + Math.random()*10)
    const kpiB = Math.round(60 - B.turns*.6 - B.tools*.15 - B.errs*1.5 + (mb.elo-1500)/12 + Math.random()*10)
    const rubA = Math.round(55 + (ma.elo-1400)/6 + Math.random()*12), rubB = Math.round(55 + (mb.elo-1400)/6 + Math.random()*12)
    const tA = kpiA+rubA, tB = kpiB+rubB
    const win = tA>=tB?'A':'B'
    setVerdict({win, kpiA, kpiB, rubA, rubB, tA, tB,
      why: win==='A'
        ? `${ma.name} reached a passing check with fewer wasted tool calls and a cleaner diff. ${mb.name} looped on a failing test before recovering.`
        : `${mb.name} diagnosed the root cause earlier and verified its fix. ${ma.name} edited unrelated files and burned extra turns.`})
    setLog(l=>[...l,{c:'j',t:`judge (${MODELS.find(m=>m.id===judge).name}): verdict -> ${win==='A'?ma.name:mb.name} WINS`},{c:'s',t:'update-elo: ratings written to DynamoDB. transcripts archived to S3.'}])
    setPhase('done')
  }
  const wm = verdict && (verdict.win==='A'?ma:mb)
  const fighting = phase==='fighting'
  return (<div>
    <div className="panel">
      <div className="row">
        <div className="col"><label>Challenge (from task library)</label>
          <select value={taskId} onChange={e=>setTaskId(e.target.value)} disabled={phase!=='idle'&&phase!=='done'}>
            {tasks.map(t=><option key={t.id} value={t.id}>[{t.type}] {t.name}</option>)}
          </select>
          <div className="small dim" style={{marginTop:6}}>Tools: {task.tools} &middot; Check: <span className="mono">{task.check}</span> &middot; Difficulty: {task.diff} &nbsp;<a href="#" onClick={e=>{e.preventDefault();onGoTasks()}} style={{color:'var(--amber)'}}>+ add new task</a></div>
        </div>
        <div className="col"><label>Red corner</label>
          <select value={a} onChange={e=>setA(e.target.value)} disabled={phase==='fighting'||phase==='judging'}>{MODELS.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select>
          <label>Blue corner</label>
          <select value={b} onChange={e=>setB(e.target.value)} disabled={phase==='fighting'||phase==='judging'}>{MODELS.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select>
        </div>
        <div className="col"><label>Judge model</label>
          <select value={judge} onChange={e=>setJudge(e.target.value)}>{MODELS.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select>
          <label>Judging mode</label>
          <select><option>KPIs + LLM judge (blinded, position-randomized)</option><option>KPIs + LLM judge, both orderings</option></select>
          <div style={{marginTop:14}}>
            <button className="btn" onClick={start} disabled={a===b||phase==='fighting'||phase==='judging'}>{phase==='idle'?'Fight!':phase==='done'?'Rematch!':'In combat...'}</button>
            {a===b && <div className="small" style={{color:'var(--red)',marginTop:6}}>Pick two different models.</div>}
          </div>
        </div>
      </div>
    </div>

    <div className="fighters">
      <div className="panel fighter red corner-red">
        <div className="disp dim small">Red corner</div>
        <div className="fname">{ma.name}</div>
        <Mech color="#ff3b30" hit={hitA} ko={phase==='done'&&verdict.win==='B'}/>
        {sa ? <><Bar label="Task progress" val={Math.round(sa.prog)} max={100} cls="red" fmt={v=>v+'%'}/>
        <div className="stats"><div className="stat"><b>{sa.turns}</b><span>Turns</span></div><div className="stat"><b>{sa.tools}</b><span>Tool calls</span></div><div className="stat"><b>{(sa.tokens/1000).toFixed(1)}k</b><span>Tokens</span></div><div className="stat"><b>${sa.cost.toFixed(2)}</b><span>Cost</span></div></div></>
        : <div className="dim small">Elo {ma.elo} &middot; {ma.w}W-{ma.l}L &middot; ctx {ma.ctx}</div>}
      </div>
      <div className="vs">VS</div>
      <div className="panel fighter blue corner-blue">
        <div className="disp dim small">Blue corner</div>
        <div className="fname">{mb.name}</div>
        <Mech color="#1e90ff" flip hit={hitB} ko={phase==='done'&&verdict.win==='A'}/>
        {sb ? <><Bar label="Task progress" val={Math.round(sb.prog)} max={100} cls="blue" fmt={v=>v+'%'}/>
        <div className="stats"><div className="stat"><b>{sb.turns}</b><span>Turns</span></div><div className="stat"><b>{sb.tools}</b><span>Tool calls</span></div><div className="stat"><b>{(sb.tokens/1000).toFixed(1)}k</b><span>Tokens</span></div><div className="stat"><b>${sb.cost.toFixed(2)}</b><span>Cost</span></div></div></>
        : <div className="dim small">Elo {mb.elo} &middot; {mb.w}W-{mb.l}L &middot; ctx {mb.ctx}</div>}
      </div>
    </div>

    {phase==='judging' && <div className="banner"><div className="big pulse disp">Judges deliberating...</div><div className="dim">Outputs anonymized and order-randomized before scoring</div></div>}
    {phase==='done' && verdict && <div className="banner">
      <div className="dim disp">And the winner is</div>
      <div className={'big disp '+(verdict.win==='A'?'winner-red':'winner-blue')}>{wm.name}</div>
      <p style={{maxWidth:760,margin:'8px auto'}}>{verdict.why}</p>
      <div style={{maxWidth:620,margin:'14px auto 0',textAlign:'left'}}>
        <div className="score"><div className="l"><b>{verdict.kpiA}</b><div className="sbar"><i style={{width:Math.min(100,verdict.kpiA)+'%'}}/></div></div><div className="m">Hard KPIs</div><div className="r"><b>{verdict.kpiB}</b><div className="sbar"><i style={{width:Math.min(100,verdict.kpiB)+'%'}}/></div></div></div>
        <div className="score"><div className="l"><b>{verdict.rubA}</b><div className="sbar"><i style={{width:Math.min(100,verdict.rubA)+'%'}}/></div></div><div className="m">LLM rubric</div><div className="r"><b>{verdict.rubB}</b><div className="sbar"><i style={{width:Math.min(100,verdict.rubB)+'%'}}/></div></div></div>
        <div className="score"><div className="l"><b>{verdict.tA}</b></div><div className="m">Total</div><div className="r"><b>{verdict.tB}</b></div></div>
      </div>
    </div>}

    <div className="panel">
      <h3 style={{marginBottom:8}}>Live fight feed <span className="dim small">(Step Functions + Fargate + judge events)</span></h3>
      <div className="feed mono" ref={feedRef}>
        {log.length===0 && <span className="dim">Pick a challenge and two fighters, then hit FIGHT. This is a simulation: no models are being called.</span>}
        {log.map((l,i)=><div key={i} className={l.c}>{l.t}</div>)}
      </div>
    </div>
  </div>)
}

function Tasks({tasks, setTasks}){
  const [f, setF] = useState({name:'',type:'Coding',prompt:'',check:'',tools:'files, shell, python'})
  function add(){ if(!f.name) return; setTasks([...tasks,{id:'t'+(tasks.length+1+Math.random()).toString(36),name:f.name,type:f.type,tools:f.tools,check:f.check||'rubric only',diff:'New'}]); setF({...f,name:'',prompt:'',check:''}) }
  return (<div className="row">
    <div className="col" style={{flex:2}}><div className="panel"><h2 style={{marginBottom:10}}>Task library</h2>
      <table><thead><tr><th>Challenge</th><th>Type</th><th>Tools</th><th>Check</th><th>Diff.</th></tr></thead>
        <tbody>{tasks.map(t=><tr key={t.id}><td><b>{t.name}</b></td><td><span className={'tag '+(t.type==='Coding'?'b':'g')}>{t.type}</span></td><td className="dim small">{t.tools}</td><td className="mono small">{t.check}</td><td>{t.diff}</td></tr>)}</tbody></table>
      <div className="note">Stored in DynamoDB. Every task runs with the same harness, tools and limits for both fighters.</div>
    </div></div>
    <div className="col"><div className="panel corner-red"><h2>Add a challenge</h2>
      <label>Name</label><input value={f.name} onChange={e=>setF({...f,name:e.target.value})} placeholder="e.g. Add retry logic to the S3 uploader"/>
      <label>Type</label><select value={f.type} onChange={e=>setF({...f,type:e.target.value})}><option>Coding</option><option>Agentic</option></select>
      <label>Prompt given to both models</label><textarea value={f.prompt} onChange={e=>setF({...f,prompt:e.target.value})}/>
      <label>Tools</label><input value={f.tools} onChange={e=>setF({...f,tools:e.target.value})}/>
      <label>Check command (optional)</label><input value={f.check} onChange={e=>setF({...f,check:e.target.value})} placeholder="pytest -q"/>
      <div style={{marginTop:14}}><button className="btn sm" onClick={add}>Add to library</button></div>
    </div></div>
  </div>)
}

function Board(){
  const rows=[...MODELS].sort((x,y)=>y.elo-x.elo)
  return (<div className="panel"><h2 style={{marginBottom:10}}>Leaderboard <span className="dim small">&middot; Elo, season 1</span></h2>
    <table><thead><tr><th>#</th><th>Model</th><th>Vendor</th><th>Elo</th><th></th><th>W-L</th><th>Win %</th></tr></thead>
    <tbody>{rows.map((m,i)=><tr key={m.id}><td className="rank">{i+1}</td><td><b>{m.name}</b></td><td className="dim">{m.vendor}</td><td className="mono">{m.elo}</td>
      <td style={{width:240}}><span className="eloBar" style={{width:((m.elo-1350)/320)*200}}/></td><td>{m.w}-{m.l}</td><td>{Math.round(m.w/(m.w+m.l)*100)}%</td></tr>)}</tbody></table>
  </div>)
}

function History(){
  return (<div className="panel"><h2 style={{marginBottom:10}}>Match history</h2>
    <table><thead><tr><th>Match</th><th>Challenge</th><th>Red</th><th>Blue</th><th>Winner</th><th>KPI score</th><th>When</th><th>Replay</th></tr></thead>
    <tbody>{HISTORY0.map(h=><tr key={h.id}><td className="mono">{h.id}</td><td>{h.task}</td><td style={{color:'var(--red)'}}>{h.a}</td><td style={{color:'var(--blue)'}}>{h.b}</td>
      <td><span className={'tag '+(h.win==='A'?'r':'b')}>{h.win==='A'?h.a:h.b}</span></td><td className="mono">{h.kpi}</td><td className="dim">{h.when}</td><td><button className="btn sm ghost">Transcript</button></td></tr>)}</tbody></table>
    <div className="note">Transcripts and artifacts live in S3; run records in DynamoDB.</div>
  </div>)
}

export default function App(){
  const [tab,setTab]=useState('arena'); const [tasks,setTasks]=useState(TASKS0)
  return (<div>
    <div className="hazard"/>
    <header className="top">
      <div><div className="logo disp">LLM <span>ARENA</span></div><div className="sub">Model combat league &middot; mock UI</div></div>
      <nav>{[['arena','Arena'],['tasks','Task library'],['board','Leaderboard'],['history','History']].map(([k,l])=><button key={k} className={tab===k?'on':''} onClick={()=>setTab(k)}>{l}</button>)}</nav>
    </header>
    <div className="hazard"/>
    <main>
      <div className="note">Demo mock: all data is simulated. The real platform runs each fighter as a Strands agent on Fargate against Bedrock, then an LLM judge scores blinded outputs.</div>
      {tab==='arena'&&<Arena tasks={tasks} onGoTasks={()=>setTab('tasks')}/>}
      {tab==='tasks'&&<Tasks tasks={tasks} setTasks={setTasks}/>}
      {tab==='board'&&<Board/>}
      {tab==='history'&&<History/>}
    </main>
  </div>)
}
