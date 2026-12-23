"use client";
import "../about.css";
import { useState } from "react";

export default function ProfilePage() {
  const [editing, setEditing] = useState(false);
  const [avatar, setAvatar] = useState("");
  const [email, setEmail] = useState("");
  const [apiKey, setApiKey] = useState("");
  function uploadAvatar(event) {
    const file = event.target.files?.[0];
    if (file) setAvatar(URL.createObjectURL(file));
  }
  const field = (label, value, setter, placeholder) => editing
    ? <label>{label}<input value={value} onChange={e => setter(e.target.value)} placeholder={placeholder} /></label>
    : <div className="account-static"><span>{label}</span><strong>{value || "—"}</strong></div>;
  return <article className="about-page profile-page"><header className="about-heading"><h1>个人资料</h1><p>账户信息与使用情况</p></header><section className="profile-dashboard"><div className="profile-info"><div className="profile-section-heading"><h2>账户信息</h2><button className="profile-edit" onClick={() => setEditing(!editing)}>{editing ? "完成" : "编辑"}</button></div><div className="account-identity"><label className="avatar-upload" title="上传或更换头像"><div className="avatar-placeholder" style={avatar ? {backgroundImage:`url(${avatar})`} : {}}><span>更换头像</span></div><input type="file" accept="image/*" onChange={uploadAvatar} /></label><div><h3>用户昵称</h3><p>user_demo_001</p></div></div><div className="account-form-row">{field("邮箱", email, setEmail, "请输入邮箱")}<div className="account-static"><span>账户余额</span><strong>—</strong></div></div><div className="account-form-row"><div className="account-static"><span>近七天 Token 使用总量</span><strong>0</strong></div><div className="account-static"><span>缓存命中率</span><strong>—</strong></div></div>{editing ? <label className="account-form-single">API Key（可选）<input value={apiKey} onChange={e => setApiKey(e.target.value)} placeholder="请输入 API Key" /></label> : <div className="account-static account-form-single"><span>API Key（可选）</span><strong>{apiKey || "—"}</strong></div>}</div><div className="profile-chart"><h2>模型使用分布</h2><div className="chart-placeholder">统计接口接入后显示模型分布</div></div><div className="profile-chart"><h2>Token 使用趋势</h2><div className="chart-placeholder">统计接口接入后显示近七天趋势</div></div></section></article>;
}

