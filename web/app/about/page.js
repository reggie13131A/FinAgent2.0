import Link from "next/link";
import "../about.css";

export default function AboutPage() {
  return <article className="about-page">
    <header className="about-heading"><h1>关于产品</h1><p>以证据、计算与审查为基础，辅助完成可追溯的投资研究。</p></header>
    <section className="about-card"><h2>一、产品定位</h2><p>本项目旨在构建面向投资研究的智能化工作台，将资料收集、公司分析、市场判断与投资决策支持整合到统一流程中。</p><h2>二、研究流程</h2><p>系统服务于个股研究与投资分析，依次完成产出选择、标的输入、材料准备、分析整合与初稿生成。事实、情景假设、计算结果、证据缺口与审查意见分别记录，避免未经验证的推断直接进入结论。</p><h2>三、智能体架构</h2><p>系统采用 LangGraph 组织业务流程，通过 Autonomous Agent 协调规划、行动与反思，并以 Skills 和 Tool Sets 连接材料读取、财务计算、市场分析、风险识别与报告生成等能力。</p><h2>四、核心原则</h2><p>系统坚持证据优先、来源可追溯、数字可复算、口径清晰和版本可回看。每项重要结论都应能够回到原始材料或明确的计算过程。用户假设只影响情景分析，不改变已经确认的事实。</p><h2>五、发展方向</h2><p>后续将完善市场状态判断、行业与个股趋势分析、组合设计、投资效用评估、最大损失测算及风险控制，使研究结果从单一公司分析延伸到完整的投资决策支持。</p></section>
    <Link className="about-back" href="/">返回工作台</Link>
  </article>;
}
