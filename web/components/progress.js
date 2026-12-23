const steps = [
  ["选产出物", "章节 + 档位"],
  ["输入标的", "公司 / 代码"],
  ["推荐研报和财报", "演示材料 / 上传"],
  ["整合材料", "检查设置"],
  ["产出初稿", "可溯源初稿"],
];

export default function Progress({step, back, subject}) {
  return <>
    <nav className="rail" aria-label="研究步骤">
      {steps.map(([label,sub],i)=><button key={label} disabled={!back||i+1>=step} onClick={()=>back(i+1)}>
        <span>{i+1}</span><b>{label}</b><small>{sub}</small>
      </button>)}
    </nav>
    <header className="heading">
      <div><span className="tag">个股研究工作台　/　0{step}</span><h1>{steps[step-1][0]}</h1></div>

    </header>
  </>;
}

