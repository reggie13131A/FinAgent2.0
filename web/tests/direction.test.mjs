import test from "node:test";
import assert from "node:assert/strict";
import {directionDisplay} from "../lib/direction.mjs";
const sample = {status:"ok",actual_as_of:"2026-12-24",direction_10d:{as_of:"2026-12-24",probability:.3571796081344,base_rate:.513759086189}};
test("方向概率、历史基准和百分点分开显示",()=>{
  assert.deepEqual(directionDisplay(sample),{up:"35.72%",other:"64.28%",baseline:"51.38%",gap:"-15.66 个百分点",label:"偏弱"});
});
test("过期、缺失、错日和无效输入不展示",()=>{
  assert.equal(directionDisplay({...sample,status:"stale"}),null);
  assert.equal(directionDisplay({...sample,actual_as_of:"2026-12-21"}),null);
  for(const probability of [null,NaN,-1,1.1]) assert.equal(directionDisplay({...sample,direction_10d:{...sample.direction_10d,probability}}),null);
});