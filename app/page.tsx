"use client";

import { useEffect, useMemo, useState } from "react";
import localSnapshot from "./observatory-data.example.json";

type Usage = { input:number; output:number; cacheRead:number; cacheWrite:number; reasoning:number; total:number };
type Task = {
  id:string; nativeSessionId:string; title:string; source:string; sourceLabel:string; model:string;
  cwd:string; project:string; startedAt:string|null; endedAt:string|null; state:string; outcome:string;
  confidence:number; turns:number; tools:number; events:number; usage:Usage;
  timing:{agentDurationMs:number;toolDurationMs:number;modelDurationMs:number;netOutputTps:number;method:string}; rawRef:string; parserVersion:string;
};
type ObservatoryData = {
  schemaVersion:number; generatedAt:string; mode:string;
  inventory:{codex:{files:number;path:string};kimi:{files:number;path:string};evalProxy:{available:boolean;bytes:number;path:string}};
  summary:{tasks:number;turns:number;tools:number;usage:Usage;timing:{agentDurationMs:number;toolDurationMs:number;modelDurationMs:number;netOutputTps:number};bySource:Array<{source:string;label:string;tasks:number;tokens:number}>;byDay:Array<{day:string;input:number;output:number;cache:number;total:number}>};
  tasks:Task[];
};

const number = (value:number) => new Intl.NumberFormat("en", { notation:value >= 100000 ? "compact" : "standard", maximumFractionDigits:1 }).format(value);
const fullNumber = (value:number) => new Intl.NumberFormat("en").format(value);
const time = (ms:number) => ms >= 3600000 ? `${(ms/3600000).toFixed(1)}h` : ms >= 60000 ? `${(ms/60000).toFixed(1)}m` : `${(ms/1000).toFixed(1)}s`;
const date = (value:string|null) => value ? new Intl.DateTimeFormat("zh-CN", { month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit" }).format(new Date(value)) : "unknown";
const duration = (task:Task) => {
  if (!task.startedAt || !task.endedAt) return "unknown";
  const seconds = Math.max(0, (new Date(task.endedAt).valueOf() - new Date(task.startedAt).valueOf()) / 1000);
  if (seconds < 60) return `${seconds.toFixed(0)}s`;
  if (seconds < 3600) return `${(seconds / 60).toFixed(1)}m`;
  return `${(seconds / 3600).toFixed(1)}h`;
};

const DAY = 86400000;
function workstreamFor(task:Task) {
  const project=String(task.project ?? "").trim();
  if (project && !["unknown","workspace","."].includes(project.toLowerCase())) return project;
  if (/^kimi code session$|^resume$|^\/exigt$/.test(task.title.trim().toLowerCase())) return "低信息会话";
  return `${task.sourceLabel || "Agent"} tasks`;
}

function TokenKpi({label,value,tone="cyan",note}:{label:string;value:number;tone?:string;note:string}) {
  return <article className="metricCard"><span>{label}</span><strong className={tone}>{number(value)}</strong><small>{note}</small></article>;
}

function aggregate(tasks:Task[]):ObservatoryData["summary"] {
  const summary = tasks.reduce((sum,task) => {
    sum.tasks += 1; sum.turns += task.turns; sum.tools += task.tools;
    for (const key of Object.keys(sum.usage) as Array<keyof Usage>) sum.usage[key] += task.usage[key] ?? 0;
    sum.timing.agentDurationMs += task.timing.agentDurationMs; sum.timing.toolDurationMs += task.timing.toolDurationMs; sum.timing.modelDurationMs += task.timing.modelDurationMs;
    const source = sum.bySource.find((item)=>item.source===task.source) ?? (()=>{const item={source:task.source,label:task.sourceLabel,tasks:0,tokens:0};sum.bySource.push(item);return item})();
    source.tasks += 1; source.tokens += task.usage.total;
    const day = task.startedAt?.slice(0,10);
    if (day) { const row=sum.byDay.find((item)=>item.day===day)??(()=>{const item={day,input:0,output:0,cache:0,total:0};sum.byDay.push(item);return item})(); row.input+=task.usage.input;row.output+=task.usage.output;row.cache+=task.usage.cacheRead+task.usage.cacheWrite;row.total+=task.usage.total; }
    return sum;
  }, {tasks:0,turns:0,tools:0,usage:{input:0,output:0,cacheRead:0,cacheWrite:0,reasoning:0,total:0},timing:{agentDurationMs:0,toolDurationMs:0,modelDurationMs:0,netOutputTps:0},bySource:[],byDay:[]} as ObservatoryData["summary"]);
  summary.timing.netOutputTps = summary.timing.modelDurationMs > 0 ? summary.usage.output/(summary.timing.modelDurationMs/1000) : 0;
  summary.byDay.sort((a,b)=>a.day.localeCompare(b.day));
  return summary;
}

function TokenChart({data}:{data:ObservatoryData["summary"]["byDay"]}) {
  const points = data.slice(-30);
  const freshMax = Math.max(1, ...points.map((item) => item.input + item.output));
  const cacheMax = Math.max(1, ...points.map((item) => item.cache));
  const totalFresh = points.reduce((sum,item)=>sum+item.input+item.output,0);
  const totalCache = points.reduce((sum,item)=>sum+item.cache,0);
  const cacheRatio = totalFresh+totalCache ? totalCache/(totalFresh+totalCache)*100 : 0;
  const polyline = (key:"input"|"output"|"cache", max:number) => points.map((item,index) => {
    const x = points.length === 1 ? 0 : index * 640 / (points.length - 1);
    const y = 150 - item[key] / max * 134;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  const labels = points.filter((_,index)=>index===0||index===points.length-1||index===Math.floor((points.length-1)/2));
  return <article className="panel realChart">
    <div className="panelHead chartHeader"><div><h2>Token usage · last 30 active days</h2><div className="legend"><span><i className="input"/>Non-cache input</span><span><i className="output"/>Output</span><span><i className="cache"/>Cache</span></div></div><div className="chartTotals"><span>Fresh <b>{number(totalFresh)}</b></span><span>Cache <b>{number(totalCache)}</b></span><span>Cache ratio <b>{cacheRatio.toFixed(1)}%</b></span></div></div>
    {!points.length ? <div className="chartEmpty">当前筛选没有带日期的 Token 数据</div> : <div className="splitCharts">
      <section><header><div><b>Fresh tokens</b><small>Input 与 Output 共用尺度</small></div><strong>peak {number(freshMax)}</strong></header><div className="miniChart"><div className="chartY"><span>{number(freshMax)}</span><span>{number(freshMax/2)}</span><span>0</span></div><svg viewBox="0 0 640 166" preserveAspectRatio="none"><path d="M0 16H640M0 83H640M0 150H640"/><polyline className="input" points={polyline("input",freshMax)}/><polyline className="output" points={polyline("output",freshMax)}/>{points.map((item,index)=><circle key={item.day} cx={points.length===1?0:index*640/(points.length-1)} cy={150-item.output/freshMax*134} r="3" className="outputPoint"><title>{item.day} · input {fullNumber(item.input)} · output {fullNumber(item.output)}</title></circle>)}</svg></div></section>
      <section><header><div><b>Cache tokens</b><small>独立尺度，不压扁 Fresh</small></div><strong>peak {number(cacheMax)}</strong></header><div className="miniChart"><div className="chartY"><span>{number(cacheMax)}</span><span>{number(cacheMax/2)}</span><span>0</span></div><svg viewBox="0 0 640 166" preserveAspectRatio="none"><path d="M0 16H640M0 83H640M0 150H640"/><polyline className="cache" points={polyline("cache",cacheMax)}/>{points.map((item,index)=><circle key={item.day} cx={points.length===1?0:index*640/(points.length-1)} cy={150-item.cache/cacheMax*134} r="3" className="cachePoint"><title>{item.day} · cache {fullNumber(item.cache)}</title></circle>)}</svg></div></section>
      <footer>{labels.map((item)=><span key={item.day}>{item.day.slice(5)}</span>)}</footer>
    </div>}
  </article>;
}

function SourceMix({summary,inventory}:{summary:ObservatoryData["summary"];inventory:ObservatoryData["inventory"]}) {
  const max = Math.max(1, ...summary.bySource.map((item) => item.tasks));
  return <article className="panel sourcePanel"><div className="panelHead"><h2>Filtered sources</h2><small>随当前筛选更新</small></div>
    <div className="sourceRows">{summary.bySource.map((item) => <div key={item.source}><span><b>{item.label}</b><small>{item.tasks} candidates</small></span><i><em style={{width:`${item.tasks/max*100}%`}}/></i><strong>{number(item.tokens)}</strong></div>)}</div>
    <div className="proxyInventory"><span>eval-proxy Raw</span><b>{inventory.evalProxy.available ? `${(inventory.evalProxy.bytes/1024/1024/1024).toFixed(2)} GB indexed` : "not found"}</b><small>V1 当前只登记 inventory，避免与 TUI usage 重复入账</small></div>
  </article>;
}

function TaskState({task}:{task:Task}) {
  const cls = task.state === "completed" ? "success" : task.state === "cancelled" ? "error" : "running";
  return <span className={`status ${cls}`}><i/>{task.state}</span>;
}

export default function Home() {
  const [data,setData] = useState<ObservatoryData>(localSnapshot as ObservatoryData);
  const [snapshotNotice,setSnapshotNotice] = useState("");
  const [source,setSource] = useState("all");
  const [model,setModel] = useState("all");
  const [workstream,setWorkstream] = useState("all");
  const [query,setQuery] = useState("");
  const [tokenBand,setTokenBand] = useState("all");
  const [minTokens,setMinTokens] = useState("");
  const [maxTokens,setMaxTokens] = useState("");
  const [datePreset,setDatePreset] = useState("all");
  const [dateFrom,setDateFrom] = useState("");
  const [dateTo,setDateTo] = useState("");
  const [showAdvanced,setShowAdvanced] = useState(false);
  const [selected,setSelected] = useState<Task|null>((localSnapshot as ObservatoryData).tasks[0] ?? null);

  useEffect(() => { fetch(`/observatory-data.json?v=${Date.now()}`).then((response) => {
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }).then((value:ObservatoryData) => { setData(value); setSelected(value.tasks[0] ?? null); }).catch(() => setSnapshotNotice("未找到本地快照，当前显示仓库内的合成示例数据。")); }, []);

  const models = useMemo(() => [...new Set(data.tasks.map((task) => task.model))].sort(), [data]);
  const workstreams = useMemo(() => [...new Set(data.tasks.map(workstreamFor))].sort(), [data]);
  const snapshotTime = new Date(data.generatedAt).valueOf();
  const applyTokenBand = (band:string) => { setTokenBand(band); const values:Record<string,[string,string]>={all:["",""],small:["","100000"],medium:["100000","1000000"],large:["1000000","10000000"],huge:["10000000",""]}; const [min,max]=values[band]; setMinTokens(min);setMaxTokens(max); };
  const applyDatePreset = (preset:string) => { setDatePreset(preset); setDateFrom("");setDateTo(""); };
  const resetFilters = () => { setSource("all");setModel("all");setWorkstream("all");setQuery("");applyTokenBand("all");applyDatePreset("all"); };
  const filtered = useMemo(() => data.tasks.filter((task) => {
    const text = `${task.title} ${task.id} ${task.project} ${task.model} ${task.sourceLabel}`.toLowerCase();
    const at=task.startedAt?new Date(task.startedAt).valueOf():0;
    const presetDays=datePreset==="1d"?1:datePreset==="7d"?7:datePreset==="30d"?30:0;
    const afterPreset=!presetDays||at>=snapshotTime-presetDays*DAY;
    const afterFrom=!dateFrom||at>=new Date(`${dateFrom}T00:00:00`).valueOf();
    const beforeTo=!dateTo||at<=new Date(`${dateTo}T23:59:59`).valueOf();
    return (source === "all" || task.source === source) && (model === "all" || task.model === model) && (workstream === "all" || workstreamFor(task) === workstream) && task.usage.total >= Number(minTokens || 0) && (!maxTokens || task.usage.total <= Number(maxTokens)) && afterPreset && afterFrom && beforeTo && (!query || text.includes(query.toLowerCase()));
  }), [data,source,model,workstream,minTokens,maxTokens,datePreset,dateFrom,dateTo,query,snapshotTime]);
  const filteredSummary = useMemo(()=>aggregate(filtered),[filtered]);
  const selectedWorkstream=selected?workstreamFor(selected):"";
  const streamTasks=useMemo(()=>selected?data.tasks.filter((task)=>workstreamFor(task)===workstreamFor(selected)).sort((a,b)=>String(a.startedAt).localeCompare(String(b.startedAt))):[],[selected,data.tasks]);
  const activeFilters=[source!=="all",model!=="all",workstream!=="all",!!query,!!minTokens,!!maxTokens,datePreset!=="all",!!dateFrom,!!dateTo].filter(Boolean).length;

  return <main id="top">
    <aside className="side"><div className="brand"><b>⌁</b><span>OBSERVATORY</span></div><nav><button className="active"><i>▦</i><span>Overview</span></button><button onClick={()=>document.getElementById("tasks")?.scrollIntoView()}><i>☑</i><span>Tasks</span></button><button onClick={()=>document.getElementById("usage")?.scrollIntoView()}><i>◈</i><span>Token usage</span></button></nav><div className="sideFoot"><div className="snapshot"><i/><b>Local snapshot</b><small>{date(data.generatedAt)}</small></div></div></aside>
    <section className="work">
      <header><div className="heading"><h1>Agent Task Observatory</h1><span className="candidateBadge">V3 · WORKSTREAMS</span></div><label className="search">⌕<input placeholder="搜索任务、项目、模型…" value={query} onChange={(event)=>setQuery(event.target.value)}/></label><div className="filters"><select value={workstream} onChange={(event)=>setWorkstream(event.target.value)}><option value="all">全部工作流</option>{workstreams.map((value)=><option key={value}>{value}</option>)}</select><select value={source} onChange={(event)=>setSource(event.target.value)}><option value="all">全部终端</option><option value="codex">Codex</option><option value="kimi-code">Kimi Code</option></select><select value={model} onChange={(event)=>setModel(event.target.value)}><option value="all">全部模型</option>{models.map((value)=><option key={value}>{value}</option>)}</select><button className={activeFilters?"filterToggle active":"filterToggle"} onClick={()=>setShowAdvanced((value)=>!value)}>筛选{activeFilters?` · ${activeFilters}`:""}</button></div></header>
      <div className="content">
        {snapshotNotice&&<section className="scopeNotice"><div><b>Synthetic fallback</b><span>{snapshotNotice}运行 <code>npm run collect</code> 可生成仅保存在本机的快照。</span></div></section>}
        <section className={showAdvanced?"filterPanel open":"filterPanel"}><div className="quickFilter"><b>时间</b>{[["all","全部"],["1d","24 小时"],["7d","7 天"],["30d","30 天"]].map(([value,label])=><button key={value} className={datePreset===value?"active":""} onClick={()=>applyDatePreset(value)}>{label}</button>)}</div><div className="quickFilter"><b>Token</b>{[["all","全部"],["small","< 100K"],["medium","100K–1M"],["large","1M–10M"],["huge","≥ 10M"]].map(([value,label])=><button key={value} className={tokenBand===value?"active":""} onClick={()=>applyTokenBand(value)}>{label}</button>)}</div><div className="rangeInputs"><label>起始日期<input type="date" value={dateFrom} onChange={(event)=>{setDateFrom(event.target.value);setDatePreset("custom")}}/></label><label>结束日期<input type="date" value={dateTo} onChange={(event)=>{setDateTo(event.target.value);setDatePreset("custom")}}/></label><label>最少 Token<input type="number" min="0" placeholder="不限" value={minTokens} onChange={(event)=>{setMinTokens(event.target.value);setTokenBand("custom")}}/></label><label>最多 Token<input type="number" min="0" placeholder="不限" value={maxTokens} onChange={(event)=>{setMaxTokens(event.target.value);setTokenBand("custom")}}/></label><button className="resetFilters" onClick={resetFilters}>清空筛选</button></div><div className="filterResult">当前命中 <b>{filtered.length}</b> / {data.tasks.length} 个任务</div></section>
        <section className="scopeNotice"><div><b>Filtered metrics</b><span>所有 Usage、趋势和吞吐均随 TUI、模型、关键词与 Token 条件更新。</span></div><div><b>Net output TPS</b><span>output tokens ÷（模型 TTFT + 流式输出时间）；工具区间被排除。Codex 使用 turn wall time − tool interval union。</span></div></section>
        <section className="metricGrid" id="usage"><TokenKpi label="Task candidates" value={filteredSummary.tasks} note={`${filteredSummary.turns} user turns`}/><TokenKpi label="Normalized tokens" value={filteredSummary.usage.total} note="input + output + cache"/><TokenKpi label="Input (non-cache)" value={filteredSummary.usage.input} tone="cyan" note="cache portion removed"/><TokenKpi label="Output" value={filteredSummary.usage.output} tone="lime" note={`${number(filteredSummary.usage.reasoning)} reasoning`}/><TokenKpi label="Cache read" value={filteredSummary.usage.cacheRead} tone="violet" note={`${filteredSummary.usage.total ? (filteredSummary.usage.cacheRead/filteredSummary.usage.total*100).toFixed(1) : 0}% of filtered total`}/><TokenKpi label="Net output TPS" value={filteredSummary.timing.netOutputTps} tone="lime" note="tool time excluded"/><TokenKpi label="Model active" value={filteredSummary.timing.modelDurationMs/1000} tone="cyan" note={time(filteredSummary.timing.modelDurationMs)}/><TokenKpi label="Tool time" value={filteredSummary.timing.toolDurationMs/1000} tone="amber" note={`${filteredSummary.tools} tool calls`}/></section>
        <section className="grid observationGrid"><TokenChart data={filteredSummary.byDay}/><SourceMix summary={filteredSummary} inventory={data.inventory}/></section>
        <section className="panel taskPanel" id="tasks"><div className="panelHead"><div><h2>Task candidates</h2><small>{filtered.length} / {data.tasks.length} visible</small></div><code>schema v{data.schemaVersion} · {data.mode}</code></div><div className="tableWrap"><table><thead><tr><th>Task</th><th>工作流</th><th>TUI / model</th><th>Token ledger</th><th>Net TPS</th><th>Turns / tools</th><th>Started</th><th>State</th></tr></thead><tbody>{filtered.map((task)=><tr key={task.id} className={selected?.id===task.id?"picked":""} onClick={()=>setSelected(task)}><td><b>{task.title}</b><small>{task.nativeSessionId}</small></td><td><span className={`streamTag ${workstreamFor(task)==="低信息会话"?"muted":""}`}>{workstreamFor(task)}</span></td><td><b>{task.sourceLabel}</b><small>{task.model}</small></td><td><b>{number(task.usage.total)}</b><small>in {number(task.usage.input)} · out {number(task.usage.output)} · cache {number(task.usage.cacheRead)}</small></td><td><b>{task.timing.netOutputTps.toFixed(1)}</b><small>tok/s · tool excluded</small></td><td>{task.turns} / {task.tools}</td><td>{date(task.startedAt)}</td><td><TaskState task={task}/></td></tr>)}</tbody></table>{!filtered.length&&<p className="empty">No task candidates match the current filters.</p>}</div></section>
      </div>
    </section>
    {selected&&<aside className="drawer"><button className="close" onClick={()=>setSelected(null)}>×</button><p>TASK CANDIDATE</p><h2>{selected.title}</h2><div className="drawerId"><span>{selected.sourceLabel} · {selected.model}</span><TaskState task={selected}/></div><div className="confidence"><span>Task boundary confidence</span><b>{Math.round(selected.confidence*100)}%</b><small>任务切分把握 · V1 rule-based placeholder</small></div><div className="facts"><div><span>Total tokens</span><b>{fullNumber(selected.usage.total)}</b></div><div><span>Net output TPS</span><b>{selected.timing.netOutputTps.toFixed(1)}</b></div><div><span>Model active</span><b>{time(selected.timing.modelDurationMs)}</b></div><div><span>Tool time</span><b>{time(selected.timing.toolDurationMs)}</b></div><div><span>Wall duration</span><b>{duration(selected)}</b></div><div><span>Turns / tools</span><b>{selected.turns} / {selected.tools}</b></div></div><h3>所在工作流 <small>{selectedWorkstream} · {streamTasks.length} 条记录</small></h3><div className="relatedTasks timeline">{streamTasks.map((task,index)=><button key={task.id} className={task.id===selected.id?"current":""} onClick={()=>setSelected(task)}><span><em>{index+1}</em><b>{task.title}</b></span><small>{date(task.startedAt)} · {task.sourceLabel}{task.id===selected.id?" · 当前任务":""}</small></button>)}</div><h3>Token ledger</h3><div className="ledger four"><span>Input<b>{fullNumber(selected.usage.input)}</b></span><span>Output<b>{fullNumber(selected.usage.output)}</b></span><span>Cache read<b>{fullNumber(selected.usage.cacheRead)}</b></span><span>Cache write<b>{fullNumber(selected.usage.cacheWrite)}</b></span></div><h3>Provenance</h3><dl><dt>Timing method</dt><dd>{selected.timing.method}</dd><dt>Project</dt><dd>{selected.project}</dd><dt>Raw events</dt><dd>{fullNumber(selected.events)}</dd><dt>Parser</dt><dd>{selected.parserVersion}</dd><dt>Raw ref</dt><dd className="pathValue">{selected.rawRef}</dd><dt>Outcome</dt><dd>{selected.outcome}</dd></dl><div className="rawNotice">Net output TPS 已排除工具执行时间；Raw 数据未被修改，可重新计算。</div></aside>}
  </main>;
}
