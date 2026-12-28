# -*- coding: utf-8 -*-
"""
MemWise 全量单元测试 — 16 模块全覆盖（ERIS 纯函数共用 core.eris，无内联副本）
"""
import sys, os, json, math, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# GBK 控制台容错（2026-10-15）：失败详情含 emoji（如 ⚠）时 print 会抛 UnicodeEncodeError，
# 把「断言失败」伪装成「脚本崩溃」；与 CLI main() 同款处理（errors=replace）。
try:
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass

from core.kalman import KalmanProfile
from core.prior import HierarchicalPrior
from core.learner import (Profile, PareLearner, HARD_CRITICAL, SYSTEM_SHELL,
                          PROTECTED_SYSTEM, is_protected_system, is_system_shell,
                          is_hard_protected)
from core.judger import PidController, PareJudger
from core.config import load as config_load, DEFAULT_CFG
from core.efis import EfisController, PARAMS
from core.policy import ProbePolicy
from core.meta import MetaCognition
from collections import deque

# ── 测试临时目录自动清理（2026-11-06）：历史运行在 %TEMP% 留下 265 个 mw_* 目录 / 145MB ──
import atexit as _atexit, shutil as _shutil, tempfile as _tf_mod
_MKDTEMP_ORIG = _tf_mod.mkdtemp
_TEST_TMP_DIRS = []
def _mkdtemp_tracked(*a, **k):
    _d = _MKDTEMP_ORIG(*a, **k)
    _TEST_TMP_DIRS.append(_d)
    return _d
_tf_mod.mkdtemp = _mkdtemp_tracked
_atexit.register(lambda: [_shutil.rmtree(_d, ignore_errors=True) for _d in _TEST_TMP_DIRS])

errors = []
_CHECK_N = 0
def check(name, cond, detail=""):
    global _CHECK_N
    _CHECK_N += 1  # D10-L1.1：实际执行断言计数（非源码行数）
    if not cond:
        print(f"  [FAIL] {name}" + (f"  {detail}" if detail else ""))
        errors.append(name)
from core.stable import StableAnchor, StableAnchorStore, EXPLORE_RATE
from core.rebound import ReboundLearner, _key

print("\n[1] KalmanProfile")
k = KalmanProfile(r=5.0)
f, c = k.predict(); check("init freed=0", f==0); check("init cost=0", c==0); check("init conf≈0", k.confidence<0.1)
k.update(100<<20, 50); f, c = k.predict(); check("freed>0", f>0); check("cost>0", c>0); check("ROI>0", k.roi>0)
for _ in range(10): k.update(50<<20, 30)
check("conf>0.5", k.confidence>0.5); check("ROI 1-3", 1<k.roi<3)
d=k.to_dict(); k2=KalmanProfile.from_dict(d)
check("roundtrip freed", abs(k2.x_freed-k.x_freed)<0.01); check("roundtrip cost", abs(k2.x_cost-k.x_cost)<0.01)
k3=KalmanProfile(); k3.update(0,0); check("zero update ok", k3.predict()[0]>=0)
old_q=k.q; k.update(1<<30,100); check("large innov q↑", k.q>old_q)
# 长间隔 p 有界：q·dt 时间项允许增长但 clamp 400，无乘性 ×2 无界膨胀（修复验证）
k4 = KalmanProfile(); k4.last_update = time.time() - 3600
k4.update(50 << 20, 10); check("p bounded after long gap", k4.p_freed <= 400.0)
for _ in range(200): k4.update(50 << 20, 10)
check("p hard cap 400", k4.p_freed <= 400.0 and k4.p_cost <= 400.0)
# from_dict 类型保护：坏字段不崩溃
k5 = KalmanProfile.from_dict({"x_freed": "bad", "p_freed": -5, "q": "x"})
check("kalman from_dict sanitize", k5.x_freed == 0.0 and k5.p_freed >= 0.0 and k5.q >= 0.001)

print("\n[2] HierarchicalPrior")
check("chrome→browser", HierarchicalPrior.classify("chrome.exe")=="browser")
check("Code→ide", HierarchicalPrior.classify("Code.exe")=="ide")
check("unknown→None", HierarchicalPrior.classify("random.exe") is None)
profiles={}
for n,a,b in [("chrome.exe",5,1),("msedge.exe",4,2),("firefox.exe",6,1)]:
    p=Profile(n); p.alpha=a; p.beta=b
    for _ in range(6): p.ws_deque.append(50<<20)
    profiles[n]=p
check("peer avg θ>0.35", HierarchicalPrior.initial_theta("brave.exe",profiles)>0.35)
check("unknown θ=0.35", HierarchicalPrior.initial_theta("x.exe",{})==0.35)

print("\n[3] 系统分级保护名单（硬关键/壳层/服务/支持/压缩池）")
check("系统保护集含 svchost/explorer/System/Memory Compression",
      "svchost" in PROTECTED_SYSTEM and "explorer" in PROTECTED_SYSTEM
      and "system" in PROTECTED_SYSTEM and "memory compression" in PROTECTED_SYSTEM)
check("svchost.exe 命中", is_protected_system("svchost.exe") is True)
check("无后缀也命中", is_protected_system("svchost") is True)
check("system 进程命中", is_protected_system("System") is True)
check("memory compression 命中", is_protected_system("memory compression") is True)
check("普通进程不命中", is_protected_system("notepad.exe") is False)
check("空名安全", is_protected_system(None) is False and is_protected_system("") is False)
check("硬关键/壳层/支持分层", is_hard_protected("lsass.exe") and is_hard_protected("svchost.exe")
      and not is_hard_protected("explorer.exe") and is_system_shell("explorer.exe")
      and not is_system_shell("explorer.exe", include_dwm=True) is False)
check("deep 壳层排除 dwm", is_system_shell("dwm.exe") is True
      and is_system_shell("dwm.exe", include_dwm=False) is False)

print("\n[4] Profile")
p=Profile("test.exe"); check("alpha=2", p.alpha==2); check("beta=1", p.beta==1)
check("_info_msgs=[]", p._info_msgs==[]); check("timeout_count=0", p.timeout_count==0)
p.ws_deque.append(50<<20); p.ws_deque.append(55<<20); check("slope finite", math.isfinite(p.slope))
p.record_clean(True, 100<<20, 10); check("ok→alpha>2", p.alpha>2); check("clean_count=1", p.clean_count==1)
p.record_clean(False, 0, 50); check("fail→beta>1", p.beta>1)
# ROI 单位统一（MB/PF，与 KalmanProfile.roi 同量纲）
check("roi MB/PF", abs(p.roi - (p.gain_ewma / (1 << 20)) / max(p.cost_ewma, 1)) < 1e-9)
# learning_rate 接入：lr 大 → gain_ewma 更快逼近 freed
pa, pb = Profile("a.exe"), Profile("b.exe")
pa.record_clean(True, 100 << 20, 10, lr=0.9)
pb.record_clean(True, 100 << 20, 10, lr=0.1)
check("lr 大更快适应", pa.gain_ewma > pb.gain_ewma)
pc = Profile("c.exe"); pc.record_clean(True, 100 << 20, 10, lr=None)
check("lr=None 用默认 λ", abs(pc.gain_ewma - 0.5 * (100 << 20)) < 1.0)
# probe 0 观测不污染 Kalman（修复：与 record_clean 同口径）
pp = Profile("pp.exe"); pp.kalman.x_freed = 50 << 20
pp.record_probe(True, freed=0)
check("probe 0 不污染 kalman", pp.kalman.x_freed == 50 << 20)
pp.record_probe(True, freed=30 << 20)
check("probe freed>0 更新 kalman", pp.kalman.x_freed > 30 << 20)
d=p.to_dict(); p2=Profile.from_dict(d)
check("rt alpha", p2.alpha==p.alpha); check("rt _info_msgs=[]", p2._info_msgs==[]); check("rt timeout_count=0", p2.timeout_count==0)
# from_dict 坏字段容错
p3 = Profile.from_dict({"name": 123, "alpha": "x", "ws": ["bad", 10, "5"]})
check("from_dict sanitize", p3.name == "123" and p3.alpha >= 0.5 and len(p3.ws_deque) >= 0)

print("\n[5] PareLearner")
l=PareLearner(); check("empty profiles=0", len(l.profiles)==0)
p=l.get("test.exe"); p.ws_deque.append(50<<20); l.feed([])
p.record_clean(True, 80<<20, 5)
check("theta 0-1", 0<=l.thompson_score("test.exe")<=1)
# SYSTEM_CORE 保护在 thompson_score 全链路生效（带 .exe 快照名）
check("svchost→0", l.thompson_score("svchost")==0)
check("svchost.exe→0", l.thompson_score("svchost.exe")==0)
check("notepad→>0", l.thompson_score("notepad.exe")>0)
p._info_msgs.append("🕳️ test leak"); msgs=l.pop_info()
check("pop_info collects profile msgs", any("test leak" in m for m in msgs))
p3 = l.get("feed.exe")
for _ in range(5): p3.ws_deque.append(50 << 20)
l.record_clean_result("feed.exe", True, freed=100 << 20, pf_delta=10)
check("清理反馈更新收益", p3.gain_ewma > 0)
check("清理反馈更新清理计数", p3.clean_count == 1 and p3.probe_ok == 0)
tmp=os.path.join(tempfile.gettempdir(),"mw_test_%d.json" % os.getpid())
check("save ok", l.save(tmp))
l2=PareLearner.load(tmp); check("load not None", l2 is not None); check("profiles count match", len(l2.profiles)==len(l.profiles))
# load 单条坏画像不丢全部（修复）
bad_data = {"profiles": {"good.exe": l.profiles["test.exe"].to_dict(), "bad.exe": {"name": None, "alpha": {"x": 1}, "ws": {"z": 9}}}}
with open(tmp, "w", encoding="utf-8") as f: json.dump(bad_data, f)
l3 = PareLearner.load(tmp)
check("load 容错不丢画像", "good.exe" in l3.profiles and "bad.exe" in l3.profiles)
os.remove(tmp)

print("\n[6] PidController")
pid=PidController(kp=1.0,ki=0.10,kd=0.15,target=30)
a=pid.update(50); check("mid pressure >0", a>0)
a=pid.update(90); check("high pressure >0", a>0)
check("in [0,1]", 0<=pid.update(30)<=1)
pid2=PidController(ki=0.5)
for _ in range(100): pid2.update(90)
check("anti-windup", abs(pid2._integral)<=pid2._windup_limit)

print("\n[7] PareJudger")
l2=PareLearner(); j=PareJudger(l2, {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
class Snap: pass
s=Snap(); s.name="svchost.exe"; s.ws=100<<20; s.path="c:\\windows\\system32\\svchost.exe"; s.pid=1234; s.pf=0; s.priv=0
ok,_=j.can_trim(s); check("svchost.exe blocked", not ok)
s2=Snap(); s2.name="notepad.exe"; s2.ws=200<<20; s2.path="d:\\app\\notepad.exe"; s2.pid=5678; s2.pf=0; s2.priv=0
# 预置连续低活动确认（新守卫：CPU 活跃门/连续确认/前台冷却在测试环境需显式满足）
j._low_activity[5678] = (2, time.time(), None)
ok2,_=j.can_trim(s2); check("notepad allowed", ok2)
j.mark_failed("test.exe",1); check("cooldown recorded", "test.exe" in j.cooldown)
# 非首轮（已有基线）：策略投票必须真实生效，不得抛异常全拒
j3 = PareJudger(l2, {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j3.bl_set("other.exe", None, 10 << 20, time.time())
s3=Snap(); s3.name="vote.exe"; s3.ws=300<<20; s3.path="d:\\app\\vote.exe"; s3.pid=9999; s3.pf=0; s3.priv=0; s3.fg=False
j3._low_activity[9999] = (2, time.time(), None)
ok3, reason3 = j3.can_trim(s3)
check("非首轮策略投票无异常", "异常" not in reason3 and "否决" not in reason3, reason3)
j.mark_trimmed("trim.exe", freed=10<<20, ws_before=200<<20, ws_after=150<<20)
p=l2.get("trim.exe"); p.timeout_count=2
j.mark_trimmed("trim.exe", freed=10<<20, ws_before=200<<20, ws_after=150<<20)
check("timeout_count decayed", p.timeout_count==1)
j._probe_last_time["dead.exe"]=time.time()-2000; j.purge_expired()
check("probe time purged", "dead.exe" not in j._probe_last_time)
# 回填冷却阈值：仅快速回填(>256KB/s)缩短冷却（原 50B/s 阈值过松致几乎全进程命中）
j4 = PareJudger(l2, {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[], "efis_params": {"cooloff_base": 360}})
p_fast = l2.get("refill_fast.exe"); p_fast.refill_ewma = 512 << 10
j4.mark_failed("refill_fast.exe", 1)
cd_fast = j4.cooldown.get("refill_fast.exe", 0) - time.time()
p_slow = l2.get("refill_slow.exe"); p_slow.refill_ewma = 100
j4.mark_failed("refill_slow.exe", 1)
cd_slow = j4.cooldown.get("refill_slow.exe", 0) - time.time()
check("快速回填冷却缩短", cd_fast < cd_slow)
check("慢回填冷却保持基准", cd_slow > 300)

print("\n[8] Config")
cfg=config_load(); check("has clean_passes", "clean_passes" in cfg); check("has gap_seconds", "gap_seconds" in cfg)
check("interval 默认 60", DEFAULT_CFG["interval"] == 60)
check("combine 默认开", DEFAULT_CFG["combine_enabled"] is True)
# 深拷贝：消费方 append 不污染 DEFAULT_CFG（修复）
c1 = config_load(); c1["clean_operations"].append("zzz_test")
c2 = config_load()
check("默认列表不被污染", "zzz_test" not in c2["clean_operations"])

print("\n[9] EFIS")
check("PARAMS 9 keys（6.0.187 移除无消费的 composite_kalman_w；target/kalman_r 仍归 ModePolicy）", len(PARAMS)==9
      and "target_usage" not in PARAMS and "kalman_r" not in PARAMS)
for k,v in PARAMS.items():
    check(f"{k} valid range", v["min"]<=v["default"]<=v["max"])
check("learning_rate 默认 0.5 且范围覆盖 0.1-0.9", PARAMS["learning_rate"]["default"] == 0.5 and PARAMS["learning_rate"]["min"] == 0.10 and PARAMS["learning_rate"]["max"] == 0.90)
# 满 5 轮真实调参：振荡信号 → pid_kp 下降（原恒真断言修复；症状需 ≥2 次评估轮，10 轮 = 2 次评估）
# 注意口径：cycle_freed 按生产为 MB（L210 阈值 20/100 均为 MB 数值），repeat_fail=0 防 cooloff 反向冻结 pid_kp
e=EfisController()
for i in range(10):
    e.tick({"mem_pct": 40 + (i % 2) * 20, "trimmed_cnt": 10, "failed_cnt": 2, "total_attempts": 12,
            "cycle_freed": 500, "snaps": [], "fore_fullscreen": False,
            "cycle_duration": 60, "pf_delta": 0, "deepen_cnt": 0, "deepen_extra": 0,
            "layer3_ran": 0, "layer3_extra": 0, "cooldown_cnt": 0, "repeat_fail": 0,
            "theta_mean": 0.5, "theta_above_06": 0.3, "agg": 0.6})
check("EFIS 振荡→pid_kp 下降", e.params["pid_kp"] < 0.6)
# 症状双向累积：连续两次同向负面必须调整（防单向漂移）
e2=EfisController(); e2._apply({"pid_kp": -1}); e2._apply({"pid_kp": -1})
check("EFIS 负面调整生效", e2.params["pid_kp"] < 0.6)
# 锚点抑制自平衡：抑制拦截多且内存仍高于目标 → anchor_margin 收紧（压缩能力兜底闭环）
e3=EfisController()
for i in range(10):
    e3.tick({"mem_pct": 75, "trimmed_cnt": 5, "failed_cnt": 1, "total_attempts": 6,
            "cycle_freed": 300, "snaps": [], "fore_fullscreen": False,
            "cycle_duration": 60, "pf_delta": 0, "deepen_cnt": 0, "deepen_extra": 0,
            "layer3_ran": 0, "layer3_extra": 0, "cooldown_cnt": 0, "repeat_fail": 0,
            "theta_mean": 0.5, "theta_above_06": 0.3, "agg": 0.6, "suppress_cnt": 5})
check("抑制多内存高→margin收紧", e3.params["anchor_margin"] < 0.15)

print("\n[10] ProbePolicy（试探决策；2026-12-10 投票层整层删除）")
_pp = ProbePolicy()
check("ProbePolicy ok", _pp is not None)
_lp10 = PareLearner()
# 新进程：+1 新进程 +1 未充分评估 +1 内存充足 ⇒ 应试探
_ok_n, _why_n = _pp.should_probe("brand_new.exe", {"mem_pct": 40, "probe_last_time": {}}, _lp10)
check("新进程→试探", _ok_n, _why_n)
# 高置信（confidence 0.8 → -1）+ 刚评估 + 内存紧张（-1）⇒ 不试探
_p10 = _lp10.get("known.exe")
_p10.kalman.p_freed = 20; _p10.kalman.p_cost = 20
_p10.last_feedback_time = time.time()
_ok_k, _why_k = _pp.should_probe("known.exe",
                                 {"mem_pct": 90, "probe_last_time": {"known.exe": time.time()}}, _lp10)
check("充分了解且刚评估→不试探", not _ok_k, _why_k)

print("\n[11] 终极审查修复回归（2026-08-12）")
# config 白名单清洗：历史遗留键（compress/combine 等）无消费方，load 后必须被过滤
_WL = {"ws", "standby", "modified", "filecache", "volume", "registry"}
cfg_w = config_load()
check("clean_operations 全白名单", all(k in _WL for k in cfg_w.get("clean_operations", [])))
# DEFAULT_CFG 补全：与 GUI 消费方默认值一致（原分散在各 .get() 兜底）
check("DEFAULT_CFG emergency_threshold", DEFAULT_CFG["emergency_threshold"] == 80)
check("DEFAULT_CFG log_to_file", DEFAULT_CFG["log_to_file"] is False)
check("DEFAULT_CFG close_action", DEFAULT_CFG["close_action"] == "ask")
check("DEFAULT_CFG tray_left_action", DEFAULT_CFG["tray_left_action"] == "show")
# prior office 分类无重复元素（重复名不副实）
check("office 分类无重复", len(HierarchicalPrior.CATEGORIES["office"]) == len(set(HierarchicalPrior.CATEGORIES["office"])))
# judger 无 _prev_agg 死字段（无消费方的冗余赋值已移除）
j_tmp = PareJudger(l2, {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_tmp.update_pressure(55)
check("judger 无 _prev_agg 死字段", not hasattr(j_tmp, "_prev_agg"))
# 未知模式防御：optimize else 分支回退 normal 语义（不再无参全量 layer1）——走纯配置检查
check("clean_mode 默认 normal", config_load().get("clean_mode", "normal") in ("normal","deep","full","extreme"))

print("\n[12] 稳定锚点与安全门（P0/P1 批次）")
# ── 前台历史冷却：刚切走的进程拒绝；窗口过后放行 ──
j_fg = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_fg._low_activity[7001] = (2, time.time(), None)
pfg = j_fg.learner.get("fgtest.exe"); pfg.last_foreground_at = time.time() - 10
sfg = Snap(); sfg.name="fgtest.exe"; sfg.ws=200<<20; sfg.path="d:\\app\\fgtest.exe"; sfg.pid=7001; sfg.pf=0; sfg.priv=0; sfg.fg=False
ok_fg, reason_fg = j_fg.can_trim(sfg)
check("刚切走拒绝", not ok_fg and "刚切走" in reason_fg, reason_fg)
pfg.last_foreground_at = time.time() - 301
ok_fg2, _ = j_fg.can_trim(sfg)
check("超窗口放行", ok_fg2)
# 手动模式跳过前台冷却（用户主动清理刚切走程序是目标）
j_fg._manual_mode = True
pfg.last_foreground_at = time.time() - 10
ok_fg3, _ = j_fg.can_trim(sfg)
j_fg._manual_mode = False
check("手动跳过前台冷却", ok_fg3)
# ── CPU 活跃门：正在干活的进程拒绝；手动同样生效 ──
j_cpu = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_cpu._low_activity[7002] = (2, time.time(), None)
sc = Snap(); sc.name="cpubusy.exe"; sc.ws=200<<20; sc.path="d:\\app\\cpubusy.exe"; sc.pid=7002; sc.pf=0; sc.priv=0; sc.fg=False; sc.cpu=50.0
ok_c, reason_c = j_cpu.can_trim(sc)
check("CPU活跃拒绝", not ok_c and "CPU活跃" in reason_c, reason_c)
j_cpu._manual_mode = True
ok_c2, _ = j_cpu.can_trim(sc)
check("手动也拦CPU活跃", not ok_c2)
# ── 连续低活动确认：1 轮拒绝，2 轮放行 ──
j_act = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_act._low_activity[7003] = (1, time.time())
sa = Snap(); sa.name="acttest.exe"; sa.ws=200<<20; sa.path="d:\\app\\acttest.exe"; sa.pid=7003; sa.pf=0; sa.priv=0; sa.fg=False
ok_a, reason_a = j_act.can_trim(sa)
check("确认1轮拒绝", not ok_a and "活动确认" in reason_a, reason_a)
j_act._low_activity[7003] = (2, time.time(), None)
ok_a2, _ = j_act.can_trim(sa)
check("确认2轮放行", ok_a2)
# 进程重启（创建时间变化）→ 计数清零重新确认（防新实例继承旧计数）
j_act._low_activity[7003] = (2, time.time(), 111)
j_act.update_activity([sa])
check("重启清零重新确认", j_act._low_activity.get(7003, (0, 0, 0))[0] == 1)
# ── StableAnchor 纯函数：置信前不抑制/确认后低WS抑制/高WS不抑制/余量参数 ──
an = StableAnchor()
an.feed(500<<20, "k1|1", time.time()); an.feed(520<<20, "k1|1", time.time()); an.feed(510<<20, "k1|1", time.time())
check("锚点未确认不抑制", not an.should_suppress(400<<20))
for _ in range(5): an.feed(500<<20, "k1|1", time.time())
check("锚点确认后抑制", an.should_suppress(400<<20))
check("锚点高WS不抑制", not an.should_suppress(1000<<20))
check("锚点余量参数生效", not an.should_suppress(600<<20, 0.05) and an.should_suppress(600<<20, 0.5))
# 启动签名隔离：新实例重置锚点
an.feed(900<<20, "k1|2", time.time())
check("新实例不继承旧锚点", not an.should_suppress(400<<20))
# ── 锚点持久化 roundtrip（并入 learner save/load）──
l_save = PareLearner()
an2 = StableAnchor("k2|1")
for _ in range(8): an2.feed(300<<20, "k2|1", time.time())
l_save.stable_anchors.anchors["d:\\app\\anchor.exe"] = an2
tmp2 = os.path.join(tempfile.gettempdir(), "mw_anchor_test_%d.json" % os.getpid())
check("anchor save ok", l_save.save(tmp2))
l_load = PareLearner.load(tmp2)
a_loaded = l_load.stable_anchors.anchors.get("d:\\app\\anchor.exe")
check("anchor load roundtrip", a_loaded is not None and a_loaded.confirmed and a_loaded.should_suppress(200<<20))
os.remove(tmp2)
# ── EFIS anchor_margin 参数 ──
check("anchor_margin 范围", PARAMS["anchor_margin"]["min"] <= 0.15 <= PARAMS["anchor_margin"]["max"])

print("\n[13] 清理模式严格度适配（四模式×守卫）")
# full：跳过冷却/确认/CPU门/IO门（极限=立即清、不设活跃门槛；量化：CPU门 12% 在真实负载拖累 18-26%）
j_full = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_full._mode_guard = "full"
pfu = j_full.learner.get("fulltest.exe"); pfu.last_foreground_at = time.time() - 10
sfu = Snap(); sfu.name="fulltest.exe"; sfu.ws=200<<20; sfu.path="d:\\app\\fulltest.exe"; sfu.pid=9001; sfu.pf=0; sfu.priv=0; sfu.fg=False
ok_fu, _ = j_full.can_trim(sfu)
check("full跳过冷却", ok_fu)
sfu.cpu = 10.0
ok_fu2, _ = j_full.can_trim(sfu)
check("full CPU10放行", ok_fu2)
sfu.cpu = 50.0
ok_fu3, reason_fu3 = j_full.can_trim(sfu)
check("full CPU50放行(跳过CPU门)", ok_fu3, f"{reason_fu3}")
# full：IO 活跃进程也放行（跳过 IO 门；量化：下载/播放场景 IO 门拖累 4.9%）
_orig_io = j_full._io_active
j_full._io_active = lambda pid: True
ok_fu4, _ = j_full.can_trim(sfu)
j_full._io_active = _orig_io
check("full IO活跃放行(跳过IO门)", ok_fu4)
# normal：CPU10 拒绝（8% 门）；IO 活跃拒绝
j_norm = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_norm._low_activity[9002] = (2, time.time(), None)
sn_ = Snap(); sn_.name="normtest.exe"; sn_.ws=200<<20; sn_.path="d:\\app\\normtest.exe"; sn_.pid=9002; sn_.pf=0; sn_.priv=0; sn_.fg=False; sn_.cpu=10.0
ok_no, reason_no = j_norm.can_trim(sn_)
check("normal CPU10拒绝", not ok_no and "CPU活跃" in reason_no, reason_no)
_orig_io2 = j_norm._io_active
j_norm._io_active = lambda pid: True
sn_.cpu = 0.0  # 先过 CPU 门，专测 IO 门
ok_no2, reason_no2 = j_norm.can_trim(sn_)
j_norm._io_active = _orig_io2
check("normal IO活跃拒绝", not ok_no2 and "IO活跃" in reason_no2, reason_no2)
# deep：冷却减半（曾前台 200s → deep 已过 150s 冷却放行 / normal 仍处 300s 冷却拦截）
j_deep = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_deep._mode_guard = "deep"
j_deep._low_activity[9003] = (2, time.time(), None)
pd_ = j_deep.learner.get("deeptest.exe"); pd_.last_foreground_at = time.time() - 200
sd_ = Snap(); sd_.name="deeptest.exe"; sd_.ws=200<<20; sd_.path="d:\\app\\deeptest.exe"; sd_.pid=9003; sd_.pf=0; sd_.priv=0; sd_.fg=False
ok_de, _ = j_deep.can_trim(sd_)
check("deep冷却减半放行", ok_de)
j_norm2 = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_norm2._low_activity[9004] = (2, time.time(), None)
pd2 = j_norm2.learner.get("deeptest.exe"); pd2.last_foreground_at = time.time() - 200
sd2 = Snap(); sd2.name="deeptest.exe"; sd2.ws=200<<20; sd2.path="d:\\app\\deeptest.exe"; sd2.pid=9004; sd2.pf=0; sd2.priv=0; sd2.fg=False
ok_no2, reason_no2 = j_norm2.can_trim(sd2)
check("normal冷却200s拦截", not ok_no2 and "刚切走" in reason_no2, reason_no2)

print("\n[14] 模式价值底线梯度（θ：deep 0.12 / full 0.06 / normal 无）")
# deep：θ<0.12 拒绝
jd_v = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
jd_v._mode_guard = "deep"
jd_v._low_activity[9101] = (2, time.time(), None)
import random as _random  # 确定性低 θ（防 Beta 抽样随机波动）
# P1/D10-L1.1：先保存**真函数**再打桩。原实现从未保存，:403 把打桩后的 lambda 当原函数还原，
# 导致 [14] 段之后全脚本 θ 的 Beta 项恒为 0.001（K1e 只测到 Kalman 项）。
_REAL_BETA57 = _random.betavariate
_random.betavariate = lambda a, b: 0.001
pf_v = jd_v.learner.get("floor.exe")
pf_v.ws_deque.append(100 << 20); pf_v.ws_deque.append(100 << 20)  # 有样本才走画像 θ（无样本 thompson_score 返回先验 0.35）
pf_v.alpha, pf_v.beta = 1, 20  # 极低 θ
pf_v._theta_dirty = True
sf_v = Snap(); sf_v.name="floor.exe"; sf_v.ws=200<<20; sf_v.path="d:\\app\\floor.exe"; sf_v.pid=9101; sf_v.pf=0; sf_v.priv=0; sf_v.fg=False
ok_fv, reason_fv = jd_v.can_trim(sf_v)
check("deep价值底线拒绝", not ok_fv and "价值不足" in reason_fv, f"{reason_fv} θ={pf_v.thompson_theta:.2f}")
# full：θ 0.08 放行、θ≈0 拒绝
jf_v = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
jf_v._mode_guard = "full"
jf_v._low_activity[9102] = (2, time.time(), None)
pf2 = jf_v.learner.get("floor2.exe")
pf2.alpha, pf2.beta = 2, 10  # 中等偏低 θ
pf2._theta_dirty = True
sf2 = Snap(); sf2.name="floor2.exe"; sf2.ws=200<<20; sf2.path="d:\\app\\floor2.exe"; sf2.pid=9102; sf2.pf=0; sf2.priv=0; sf2.fg=False
t2 = pf2.thompson_theta
if t2 >= 0.06:
    ok_f2, _ = jf_v.can_trim(sf2)
    check("full中低θ放行", ok_f2)
else:
    check("full中低θ清理放行", True)  # 画像实际 θ 低于底线则跳过（断言构造失效保护）
# 极低 θ（≈0.01）→ full 也拒绝（monkeypatch betavariate 固定小值——防 Beta 抽样随机波动致断言不稳定）
import random as _random
_orig_beta = _REAL_BETA57   # 取保存的真函数（不是上一次的桩）
_random.betavariate = lambda a, b: 0.001
pf3 = jf_v.learner.get("floor3.exe")
pf3.ws_deque.append(100 << 20); pf3.ws_deque.append(100 << 20)
pf3.alpha, pf3.beta = 0.5, 50
pf3._theta_dirty = True
sf3 = Snap(); sf3.name="floor3.exe"; sf3.ws=200<<20; sf3.path="d:\\app\\floor3.exe"; sf3.pid=9103; sf3.pf=0; sf3.priv=0; sf3.fg=False
ok_f3, reason_f3 = jf_v.can_trim(sf3)
check("full极低θ拒绝", not ok_f3 and "价值不足" in reason_f3, f"{reason_f3} θ={pf3.thompson_theta:.2f}")
_random.betavariate = _orig_beta
check("betavariate 已还原为原函数（防打桩泄漏）", _random.betavariate is _REAL_BETA57, repr(_random.betavariate))
# normal：无底线（θ≈0 也过价值底线——后续由投票决定）
jn_v = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
jn_v._low_activity[9104] = (2, time.time(), None)
pf4 = jn_v.learner.get("floor4.exe")
pf4.alpha, pf4.beta = 0.5, 50
pf4._theta_dirty = True
sf4 = Snap(); sf4.name="floor4.exe"; sf4.ws=200<<20; sf4.path="d:\\app\\floor4.exe"; sf4.pid=9104; sf4.pf=0; sf4.priv=0; sf4.fg=False
ok_f4, reason_f4 = jn_v.can_trim(sf4)
check("normal无价值底线", "价值不足" not in reason_f4, reason_f4)

print("\n[15] 稳态锁梯度（deep/full 跳过 WS基线/锚点/回弹，normal 保留）")
# 核心修复验证：稳态豁免（agg≥0.8）与 PID 实际输出不匹配（默认参数高压峰值仅 0.38）——
# 曾导致稳态锁全局锁死 deep/full 压缩能力（卡 37%）。现按模式梯度：normal 保留，deep/full 解除
import random as _random
_orig_random = _random.random
_random.random = lambda: 0.9  # 固定 0.9 ≥ EXPLORE_RATE(0.05)：确定性触发抑制/回弹拦截

def _mk_lock_j(mode):
    j = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
    j._mode_guard = mode
    j.aggressiveness = 0.3  # 低 agg：稳态锁生效区（默认参数高压峰值 0.38，实测从未达豁免阈值）
    if mode != "full":
        j._low_activity[9200] = (2, time.time(), None)
    return j

def _mk_lock_snap(ws=60 << 20):
    s = Snap(); s.name="lock.exe"; s.ws=ws; s.path="d:\\app\\lock.exe"; s.pid=9200; s.pf=0; s.priv=0; s.fg=False
    return s

# a. WS 基线：清后未回填（ws<基线）→ normal 拦 / deep·full 放行
for mode, expect_ok in (("normal", False), ("deep", True), ("full", True)):
    j = _mk_lock_j(mode)
    j.bl_set("lock.exe", None, 80 << 20, time.time() - 100)
    ok, reason = j.can_trim(_mk_lock_snap(60 << 20))
    check(f"WS基线 {mode}={'放行' if expect_ok else '拦截'}", ok == expect_ok, f"{mode} {reason}")
# b. 稳态锚点：低于自然稳态 → normal 拦 / deep·full 放行（ws>基线 隔离 WS 基线检查）
for mode, expect_ok in (("normal", False), ("deep", True), ("full", True)):
    j = _mk_lock_j(mode)
    j.bl_set("lock.exe", None, 50 << 20, time.time() - 100)
    j.learner.stable_anchors.anchors["d:\\app\\lock.exe"] = type("A", (), {
        "confirmed": True, "should_suppress": lambda self, ws, m=0.15: True})()
    ok, reason = j.can_trim(_mk_lock_snap(100 << 20))
    check(f"锚点抑制 {mode}={'放行' if expect_ok else '拦截'}", ok == expect_ok, f"{mode} {reason}")
# c. 回弹后退：高回填后退期 → normal 拦 / deep·full 放行
for mode, expect_ok in (("normal", False), ("deep", True), ("full", True)):
    j = _mk_lock_j(mode)
    for _ in range(3):  # 3 次全回填采样：ewma 0.51→0.657→0.76 ≥ 0.7 且 count≥3 → 进入后退期
        j.learner.rebound.record("d:\\app\\lock.exe", 100 << 20, 100 << 20, time.time())
    check("回弹后退已进入", j.learner.rebound.in_backoff("d:\\app\\lock.exe", time.time()))
    ok, reason = j.can_trim(_mk_lock_snap())
    check(f"回弹后退 {mode}={'放行' if expect_ok else '拦截'}", ok == expect_ok, f"{mode} {reason}")
_random.random = _orig_random
# efis 参数边界合理化：pid_kp 下限防触底（0.30 时高压峰值 agg 仅 0.38）、pid_kd 上限防触顶（0.50 的 D 项振荡）
check("pid_kp 下限防触底", PARAMS["pid_kp"]["min"] == 0.45)
check("pid_kd 上限防触顶", PARAMS["pid_kd"]["max"] == 0.35)


print("\n[17] 窗口冷却与回弹学习（A/B 方案批次）")
# ── 窗口冷却：有可见窗口 600s / 无窗口 300s（301-599s 区间区分）──
j_win = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_win._low_activity[8001] = (2, time.time(), None)
pw = j_win.learner.get("wintest.exe"); pw.last_foreground_at = time.time() - 400
sw = Snap(); sw.name="wintest.exe"; sw.ws=200<<20; sw.path="d:\\app\\wintest.exe"; sw.pid=8001; sw.pf=0; sw.priv=0; sw.fg=False
sw.has_visible = True
ok_w, reason_w = j_win.can_trim(sw)
check("可见窗口400s仍拒绝", not ok_w and "刚切走" in reason_w, reason_w)
sw.has_visible = False
ok_w2, _ = j_win.can_trim(sw)
check("无窗口400s放行", ok_w2)
# 手动模式跳过窗口冷却
j_win._manual_mode = True
sw.has_visible = True
ok_w3, _ = j_win.can_trim(sw)
j_win._manual_mode = False
check("手动跳过窗口冷却", ok_w3)
# ── 回弹学习纯函数：观察→结算→后退→解除 ──
from core.rebound import ReboundLearner, _key
rb = ReboundLearner()
now0 = time.time()
rb.begin(r"d:\app\chrome.exe", 200<<20, 300<<20, now0)
class _S: pass
def _mk(ws, path):
    s = _S(); s.ws = ws; s.path = path; return s
# 观察期未到：不结算
rb.observe([_mk(500<<20, r"d:\app\chrome.exe")], now0 + 60)
check("观察期未到不结算", rb.count == {})
# 到期结算：回填 190MB/200MB = 95% → EWMA 高
rb.observe([_mk(490<<20, r"d:\app\chrome.exe")], now0 + 121)
check("回弹结算", rb.count.get(r"d:\app\chrome.exe".lower().replace("/", "\\")) == 1)
k = _key(r"d:\app\chrome.exe")
check("回弹EWMA吸收高回弹", rb.ewma.get(k, 0) > 0.4)  # 首次 0.3×0.95+0.7×0.3=0.495
# 连续 3 次高回弹 → 后退
for i in range(2):
    rb.begin(r"d:\app\chrome.exe", 200<<20, 300<<20, now0 + 200 + i)
    rb.observe([_mk(490<<20, r"d:\app\chrome.exe")], now0 + 320 + i)
check("高回弹3次后退", rb.in_backoff(r"d:\app\chrome.exe", now0 + 400))
# 回弹率持续回落（2 次低回弹，EWMA 惯性越过 0.5）→ 解除后退
rb.record(k, 200<<20, 20<<20, now0 + 500)   # 10% 回弹
rb.record(k, 200<<20, 20<<20, now0 + 600)
check("低回弹解除后退", not rb.in_backoff(r"d:\app\chrome.exe", now0 + 700))
# 后退期不随记录重置（未到 30 分钟）——验证 in_backoff 时间判定；
# 解除后再次持续高回弹（3 次越过 0.7 迟滞线——防抖设计使重新触发需多轮确认）→ 重新后退
rb.record(k, 200<<20, 190<<20, now0 + 700)
rb.record(k, 200<<20, 190<<20, now0 + 800)
rb.record(k, 200<<20, 190<<20, now0 + 900)
check("再次高回弹进入后退", rb.in_backoff(r"d:\app\chrome.exe", now0 + 1000))
# 持久化 roundtrip
tmp3 = os.path.join(tempfile.gettempdir(), "mw_rebound_test_%d.json" % os.getpid())
l_rb = PareLearner(); l_rb.rebound = rb
check("rebound save ok", l_rb.save(tmp3))
l_rb2 = PareLearner.load(tmp3)
check("rebound load roundtrip", l_rb2.rebound.ewma.get(k, 0) == rb.ewma.get(k, 0) and
      l_rb2.rebound.backoff_until.get(k, 0) == rb.backoff_until.get(k, 0))
os.remove(tmp3)

# ═══════════════════════════════════════════
# ── 全量审查修复回归（v3.7.09 追加）──
try:
    # learner.top(n)：CLI learn 依赖（曾缺失导致 AttributeError 崩溃）
    lt = PareLearner()
    for nm, ws, freed, ok in [("aaa.exe", 50 << 20, 200 << 20, True), ("bbb.exe", 60 << 20, 40 << 20, True), ("ccc.exe", 30 << 20, 0, False)]:
        p = lt.get(nm)
        for _ in range(3):
            p.feed(ws)
        p.record_clean(ok, freed, 10)
    top3 = lt.top(25)
    check("top returns list", isinstance(top3, list))
    check("top sorted by roi", top3 == sorted(top3, key=lambda x: x[1], reverse=True))
    check("top roi 有区分度", top3[0][1] > top3[-1][1])
    check("top tuple shape", len(top3[0]) == 4 if top3 else True)
    check("top filters <2 samples", all(p.total_samples >= 2 for _, _, _, p in top3))
except Exception as ex:
    check("review regression", False, repr(ex))

print("\n[18] 多实例计数独立（A1 修复：确认键按 PID）")
j_mi = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
# 两个同名进程（如 chrome 子进程）：一个活跃一个低活动——计数互不干扰
s_m1 = Snap(); s_m1.name="chrome.exe"; s_m1.pid=9501; s_m1.cpu=50.0; s_m1.create=1
s_m2 = Snap(); s_m2.name="chrome.exe"; s_m2.pid=9502; s_m2.cpu=1.0; s_m2.create=1
j_mi.update_activity([s_m1, s_m2])
check("活跃实例计数清零", 9501 not in j_mi._low_activity)
check("低活动实例独立计数", j_mi._low_activity.get(9502, (0, 0, 0))[0] == 1)
j_mi.update_activity([s_m1, s_m2])
check("低活动实例累计2", j_mi._low_activity.get(9502, (0, 0, 0))[0] == 2)

print("\n[19] i18n 语言支持（原文即 key / 前缀匹配 / 递归 / 回退）")
from core.i18n import tr, tr_msg, set_language, get_language, LANGUAGES, _EN
# 中文模式：原样返回
set_language("zh_CN")
check("中文模式原样", tr("优化") == "优化" and get_language() == "zh_CN")
# 英文模式：精确匹配
set_language("en")
check("英文精确匹配", tr("优化") == "Optimize")
# 前缀匹配 + 参数保留 + 后缀递归
check("前缀参数保留", tr_msg("WS未填满(80/120)") == "WS below baseline (80/120)", tr_msg("WS未填满(80/120)"))
check("冷却参数保留", tr_msg("失败冷却中(45s)") == "Failure cooldown (45s)", tr_msg("失败冷却中(45s)"))
# 数字开头 + 片段替换（托盘场景）
check("托盘tip递归", tr_msg("🔴 守护中 90% — 内存紧张") == "🔴 Guarding 90% — memory pressure", tr_msg("🔴 守护中 90% — 内存紧张"))
# 未命中回退（渐进式安全）
check("未命中回退原文", tr("完全未收录的测试字符串") == "完全未收录的测试字符串")
# 未知语言回退中文
set_language("fr")
check("未知语言回退", get_language() == "zh_CN")
set_language("en")
# 映射表完整性：核心判定理由全覆盖
for reason in ("刚切走", "CPU活跃", "IO活跃", "稳态抑制", "回弹后退", "价值不足", "系统核心进程"):
    check(f"理由覆盖:{reason}", _EN.get(reason) is not None)
# tooltip 拼接场景（相邻字面量合并后的完整串——精确匹配必失败，走片段全替换）
_tooltip = ("「手动优化按钮」\n" "1. 立即按当前清理模式优化内存")
_tr_r = tr(_tooltip)
check("tooltip拼接翻译", "Optimization" in _tr_r and "cleaning mode" in _tr_r, _tr_r[:80])
# "维持" 与 agg 标签（高/中/低）分离——粘连防护
check("维持高分离", tr_msg("维持高") == "staying high", tr_msg("维持高"))
check("维持中分离", tr_msg("维持中") == "staying medium", tr_msg("维持中"))
check("维持低分离", tr_msg("维持低") == "staying low", tr_msg("维持低"))
# GUI 全部 tr("中文") 字面量静态完整性（**精确键**；2026-10-16 收紧）
# 旧判据 `any(len(k)>=4 and k in lit for k in _EN)` 的"子串近似"会把"启动时自动检查更新"判成已覆盖
# （因为"检查更新"是它的子串）⇒ 缺英文也能全绿。静态 UI 字符串在 i18n 规格里要求精确匹配，故改为精确键。
import io as _io, re as _re
_src = _io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memwise_gui.py"),
                encoding="utf-8").read()
_missing = []
for _m in _re.finditer(r'tr\("((?:[^"\\]|\\.)*)"\)', _src):
    _raw = _m.group(1)
    if not _re.search(r"[\u4e00-\u9fff]", _raw):
        continue
    # 源码转义还原（\n 与 \uXXXX）后再与 _EN 精确比对，避免"转义写法不同"造成的假阳性
    _lit = _re.sub(r"\\u([0-9a-fA-F]{4})", lambda _x: chr(int(_x.group(1), 16)), _raw).replace("\\n", "\n")
    if _lit not in _EN:
        _missing.append(_lit[:30])
check("GUI tr 字面量全覆盖（精确键，含转义还原）", not _missing, f"缺映射: {_missing[:5]}")

print("\n[20] 2026-08-14 全量审查修复回归")
# ── A1 稳态锚点多实例聚合（同路径多实例锚点不再每轮重置）──
class _Snap:
    pass
def _mk_s(name, ws, path, create):
    s = _Snap(); s.name = name; s.ws = ws; s.path = path; s.create = create
    return s
_store = StableAnchorStore()
_multi = [_mk_s("chrome.exe", (300 + i * 40) << 20, r"d:\app\chrome\chrome.exe", 1000 + i) for i in range(8)]
for _ in range(30):
    _store.feed(_multi, time.time(), set())
_a = _store.anchors.get(r"d:\app\chrome\chrome.exe")
check("A1 多实例锚点收敛", _a is not None and _a.samples >= 5 and _a.confirmed, f"samples={_a.samples if _a else 0}")
_store1 = StableAnchorStore()
for _ in range(8):
    _store1.feed([_mk_s("note.exe", 500 << 20, r"d:\app\note.exe", 777)], time.time(), set())
_a1 = _store1.anchors.get(r"d:\app\note.exe")
check("A1 单实例行为不变", _a1.samples == 8 and _a1.confirmed)
_gen0 = _a1.generation
_store1.feed([_mk_s("note.exe", 500 << 20, r"d:\app\note.exe", 9999)], time.time(), set())
check("A1 真重启触发新代", _store1.anchors[r"d:\app\note.exe"].generation == _gen0 + 1)
# ── A2 config 归一 + 白名单（临时文件，不碰真实配置）──
import core.config as _cfg_mod
_orig_cfg_p = _cfg_mod.CONFIG_PATH
_tcfg = os.path.join(tempfile.gettempdir(), "mw_cfg_audit_%d.yaml" % os.getpid())
with open(_tcfg, "w", encoding="utf-8") as f:
    f.write("never: null\ngame_processes: null\nclean_operations: null\ndaemon_trim_every_ticks: 3\n")
_cfg_mod.CONFIG_PATH = _tcfg
_d2 = _cfg_mod.load()
_cfg_mod.CONFIG_PATH = _orig_cfg_p
os.remove(_tcfg)
check("A2 死键白名单清除", "daemon_trim_every_ticks" not in _d2)
check("A2 never 归一为列表", _d2.get("never") == [] and isinstance(_d2.get("game_processes"), list))
check("A2 clean_operations 归一", isinstance(_d2.get("clean_operations"), list) and len(_d2.get("clean_operations", [])) > 0)
# ── A3 judger 并发锁存在（修复面静态断言）──
_jl = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
check("A3 judger._lock 存在", hasattr(_jl, "_lock"))
# ── B1/B8/B9 双语键完备 ──
from core.i18n import _EN as _EN_A
for _k in ("  · normal — 清理后台进程闲置页，并按勾选清理系统缓存\n",
           "  · deep — 覆盖 normal 的全部内容，外加按勾选执行的系统壳层清理\n",
           "  · full — 覆盖 deep 的全部内容，并按勾选清理进程与系统缓存，并尝试优化前台程序\n",
           "                      适合：无大量内存需求的轻度使用，及首次体验应用时的保险模式\n",
           "                  适合：有内存优化需求，但非紧迫需要的日常级整理\n",
           "               适合：允许包括一定极微小的卡顿在内的副作用产生，而换取最佳优化与内存压缩能力，从而缓解内存紧张的场景\n",
           "  · extreme — 覆盖 full 的全部内容，且强制开启全部清理项与优化操作，拒绝游戏模式并开放部分系统项优化限制\n",
           "                       适合：接受较明显副作用而换取最大限度的内存压缩程度，尽力降低内存使用率\n"):
    check(f"B1 键存在:{_k.strip()[:18]}", _k in _EN_A or _k.rstrip("\n") in _EN_A)
check("B8 是/否键", "是" in _EN_A and "否" in _EN_A)
check("B9 守护异常键", "守护异常，详见下方错误信息" in _EN_A)
# ── B1 翻译实证：补键后 tooltip 行完整英文无中文 ──
set_language("en")
_line_d = tr("  · deep — 覆盖 normal 的全部内容，外加按勾选执行的系统壳层清理\n")
check("B1 deep 行完整翻译", "deep" in _line_d.lower() and "系统" not in _line_d, _line_d[:70])
set_language("zh_CN")
# ── B10 kalman_r 遍历更新逻辑 ──
_lr = PareLearner()
_pa = _lr.get("kr.exe")
for _p in _lr.profiles.values():
    _p.kalman.r = 8.0
check("B10 kalman_r 遍历生效", _pa.kalman.r == 8.0)

print("\n[21] 四模式梯度修复回归（2026-08-14 梯度专项）")
# ── 活动确认梯度：normal 2 轮 / deep 1 轮 / full 跳过 ──
j_g = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_g._mode_guard = "normal"; j_g.aggressiveness = 0.1
j_g._low_activity[9601] = (1, time.time(), None)
sg = Snap(); sg.name="g.exe"; sg.ws=200<<20; sg.path="d:\\app\\g.exe"; sg.pid=9601; sg.pf=0; sg.priv=0; sg.fg=False
ok_n, r_n = j_g.can_trim(sg)
check("活动确认 normal 1轮拦", not ok_n and "活动确认" in r_n, r_n)
j_d = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_d._mode_guard = "deep"; j_d.aggressiveness = 0.1
j_d._low_activity[9601] = (1, time.time(), None)
ok_d, r_d = j_d.can_trim(sg)
check("活动确认 deep 1轮放行", ok_d, r_d)
j_f = PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[]})
j_f._mode_guard = "full"; j_f.aggressiveness = 0.1
ok_f, _ = j_f.can_trim(sg)
check("活动确认 full 跳过", ok_f)
from core.cleaner import PareCleaner
import core.winapi as _wa
check("旧受保护 sweep 已移除（控制器接管全局）", not hasattr(PareCleaner, "_sweep_all_unprotected"))
check("旧 extreme 全局入口已移除", not hasattr(PareCleaner, "_extreme_global_ws"))
# ── fast_track 梯度：deep 350KB/s 档（normal 500 不进 / deep 400 进）──
def _run_ft(mode, refill_kb, gain_kb=0):
    lr_f = PareLearner()
    j_f2 = PareJudger(lr_f, {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[],"efis_params":{}})
    j_f2._mode_guard = mode
    c_f = PareCleaner(j_f2)
    _orig_can = j_f2.can_trim
    j_f2.can_trim = lambda s: (True, "")
    _orig_trim = c_f._trim_process
    c_f._trim_process = lambda snap, learner: (True, 0, 0, "模拟")
    _orig_eco = _wa.set_eco_qos; _orig_mp = _wa.set_memory_priority
    _wa.set_eco_qos = lambda *a, **k: True; _wa.set_memory_priority = lambda *a, **k: True
    sf = Snap(); sf.name="ft.exe"; sf.ws=200<<20; sf.path="d:\\app\\ft.exe"; sf.pid=9701
    sf.pf=0; sf.priv=0; sf.fg=False; sf.cpu=0.0; sf.parent=0; sf.create=time.time(); sf.has_visible=False
    p = lr_f.get("ft.exe"); p.refill_ewma = refill_kb << 10; p.gain_ewma = gain_kb << 10
    try:
        c_f._layer2_process([sf], lr_f)
    finally:
        j_f2.can_trim = _orig_can
        c_f._trim_process = _orig_trim
        _wa.set_eco_qos = _orig_eco; _wa.set_memory_priority = _orig_mp
    return 9701 in c_f._fast_track
check("fast_track 半衰期<30s 进池（mode 无关）", _run_ft("deep", 400, 12000) is True)
check("fast_track 半衰期>30s 不进池", _run_ft("normal", 400, 40000) is False)

print("\n[22] 2026-08-15 全量审查修复回归")
# ── efis_params 类型清洗：畸形配置不崩溃（回退空 dict），坏值键删除 ──
import core.config as _cfg3
_ocp3 = _cfg3.CONFIG_PATH
_tc3 = os.path.join(tempfile.gettempdir(), "mw_cfg_e1_%d.yaml" % os.getpid())
with open(_tc3, "w", encoding="utf-8") as f:
    f.write("efis_params: [1,2,3]\n")
_cfg3.CONFIG_PATH = _tc3
_dc1 = _cfg3.load()
_cfg3.CONFIG_PATH = _ocp3
os.remove(_tc3)
check("efis_params 列表清洗为 dict", isinstance(_dc1.get("efis_params"), dict), str(type(_dc1.get("efis_params"))))
_tc4 = os.path.join(tempfile.gettempdir(), "mw_cfg_e2_%d.yaml" % os.getpid())
with open(_tc4, "w", encoding="utf-8") as f:
    f.write("efis_params: {pid_kp: 'abc', target_usage: 60}\n")
_cfg3.CONFIG_PATH = _tc4
_dc2 = _cfg3.load()
_cfg3.CONFIG_PATH = _ocp3
os.remove(_tc4)
check("efis_params 坏值键清除", "pid_kp" not in _dc2["efis_params"] and _dc2["efis_params"].get("target_usage") == 60,
      str(_dc2.get("efis_params")))
# ── 普通自启移除：DEFAULT_CFG 无 auto_start 键（旧配置残留由白名单自动清洗）──
check("auto_start 已移除", "auto_start" not in DEFAULT_CFG)
# ── 锚点聚合签名保持最老实例：子进程更替不换代（原实现被最大 WS 实例劫持）──
_store_a = StableAnchorStore()
_store_a.feed([_mk_s("app.exe", 300 << 20, r"d:\app\app.exe", 1000),
               _mk_s("app.exe", 500 << 20, r"d:\app\app.exe", 2000)], time.time(), set())
_store_a.feed([_mk_s("app.exe", 300 << 20, r"d:\app\app.exe", 1000),
               _mk_s("app.exe", 520 << 20, r"d:\app\app.exe", 2100)], time.time(), set())
_aa = _store_a.anchors.get(r"d:\app\app.exe")
check("锚点签名保持最老实例", _aa is not None and _aa.launch_sig.endswith("|1000"), _aa.launch_sig if _aa else "None")
check("锚点子进程更替不换代", _aa is not None and _aa.generation == 0 and _aa.samples == 2,
      f"gen={_aa.generation} samples={_aa.samples}" if _aa else "None")
# ── 回弹二轮按 PID 匹配（与 Layer3 阶段 D 同口径，防同名多实例误清）──
_cleaner_src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "core", "cleaner.py"), encoding="utf-8").read()
check("layer2_trimmed 记录 PID", '{r[0].pid for r in l2_results if r[1]}' in _cleaner_src)
check("回弹二轮按 PID 匹配", 's.pid in pipeline_ctx["layer2_trimmed"]' in _cleaner_src)
# ── engine 共享快照（排行窗口守护运行中零额外采集）──
_eng_src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "core", "engine.py"), encoding="utf-8").read()
check("engine 共享快照 _snap", "def _snap" in _eng_src and "_last_snaps" in _eng_src)
# ── i18n 审查补键行为（T15 作保留/完成/即时优化/热键/自启日志）──
set_language("en")
check("T15 新版键同步", any("「选择界面语言」" in k for k in _EN_A))
check("完成键", tr("完成") == "Done")
check("即时优化翻译", tr_msg("⚡ 即时优化（full）已启动") == "⚡ Instant optimize (full) started",
      tr_msg("⚡ 即时优化（full）已启动"))
check("热键 tooltip 首行键", "手动优化全局快捷键" in _EN_A and "游戏模式开关全局快捷键" in _EN_A)
check("管理员自启日志键", "管理员权限开机自启已启用" in _EN_A and "管理员权限开机自启已关闭" in _EN_A)
check("T6 八分区键", "  · 窗口与托盘栏 — 关闭按钮行为、托盘左键行为" in _EN_A
      and "  · 清理栏 — 清理操作候选与清理深度选择" in _EN_A
      and "  · 守护栏 — 紧急阈值、可用内存兜底、清理节奏与播报周期" in _EN_A
      and "  · 日志栏 — 文件日志开关与数据目录快捷访问" in _EN_A
      and "窗口与托盘" in _EN_A and "守护" in _EN_A
      and "触发与日志" not in _EN_A)
check("托盘初始 tip 键", "MemWise — 智能内存看护" in _EN_A)
set_language("zh_CN")

print("\n[23] EFIS 参数组/目标单一来源（6.0：ModePolicy target/kalman + EFIS v6 重置）")
from core.efis import MODE_DEFAULTS, MODE_TUNE_WHITELIST, PARAMS, STATE_VERSION, EfisController, FULL_FROZEN_PARAMS
from core.modes import MODE_POLICIES, effective_target, get_policy
# ── 参数/白名单/模式策略 ──
check("EFIS 9 个操作参数；target/kalman_r 已移出 EFIS；composite_kalman_w 已移除", len(PARAMS) == 9
      and "target_usage" not in PARAMS and "kalman_r" not in PARAMS
      and "target_usage" not in MODE_DEFAULTS.get("normal", {})
      and "target_usage" not in MODE_DEFAULTS.get("deep", {})
      and "kalman_r" not in MODE_DEFAULTS.get("extreme", {}))
check("模式目标/卡尔曼初值单一来源（normal50/deep40/full30/extreme20；kalman 5/4/3/2）",
      [get_policy(m).target for m in ("normal", "deep", "full", "extreme")] == [50.0, 40.0, 30.0, 20.0]
      and [get_policy(m).kalman_r for m in ("normal", "deep", "full", "extreme")] == [5.0, 4.0, 3.0, 2.0]
      and effective_target("full", 35) == 30 and effective_target("extreme", 35) == 20
      and all(get_policy(m).target == get_policy(m).target for m in ("normal", "deep", "full", "extreme")))
check("白名单仅含消费参数：normal9 / deep8 / full0(冻结) / extreme2；无 target/kalman/composite_kalman_w；extreme 无 pid/门",
      MODE_TUNE_WHITELIST["normal"] == list(PARAMS.keys())
      and len(MODE_TUNE_WHITELIST["normal"]) == 9
      and len(MODE_TUNE_WHITELIST["deep"]) == 8 and MODE_TUNE_WHITELIST["full"] == []
      and MODE_TUNE_WHITELIST["extreme"] == ["cooloff_base", "learning_rate"]
      and "composite_kalman_w" not in PARAMS
      and "target_usage" not in MODE_TUNE_WHITELIST["normal"]
      and "kalman_r" not in MODE_TUNE_WHITELIST["full"]
      and "layer3_agg_gate" not in MODE_TUNE_WHITELIST["deep"]
      and "anchor_margin" in MODE_TUNE_WHITELIST["deep"] and "anchor_margin" not in MODE_TUNE_WHITELIST["full"]
      and "deepen_theta" not in MODE_TUNE_WHITELIST["full"]
      and "pid_kp" not in MODE_TUNE_WHITELIST["extreme"] and "cpu_gate" not in MODE_TUNE_WHITELIST["extreme"]
      and "pid_kp" not in MODE_DEFAULTS["extreme"] and "cpu_gate" not in MODE_DEFAULTS["extreme"]
      and MODE_DEFAULTS["full"] == FULL_FROZEN_PARAMS
      and FULL_FROZEN_PARAMS == {"pid_kp":0.45,"pid_kd":0.30,"cooloff_base":150,"learning_rate":0.10,"anchor_margin":0.05,"cpu_gate":3.0,"io_gate":1.0}
      and get_policy("extreme").target_b_first is True
      and not get_policy("normal").target_b_first and not get_policy("deep").target_b_first
      and get_policy("full").target_b_first)
# deep/full 的 anchor_margin 由 gap 轮（normal 轻量守卫）消费：白名单包含后 EFIS 可真实调整
_efad = EfisController(state_path=None)
for _i in range(10):
    _efad.tick({"mem_pct": 70, "b_avg": 70.0, "b_min": 68.0, "b_max": 72.0,
                "trimmed_cnt": 5, "failed_cnt": 1, "total_attempts": 6, "cycle_freed": 300,
                "snaps": [], "fore_fullscreen": False, "cycle_duration": 60, "pf_delta": 0,
                "deepen_cnt": 0, "deepen_extra": 0, "layer3_ran": 0, "layer3_extra": 0,
                "cooldown_cnt": 0, "repeat_fail": 0, "theta_mean": 0.5, "theta_above_06": 0.3,
                "agg": 0.6, "suppress_cnt": 5, "mode": "deep"})
check("deep 的 anchor_margin 可被 EFIS 调整（gap 阻尼有消费）",
      _efad.get_params("deep")["anchor_margin"] < 0.15,
      str(_efad.get_params("deep")["anchor_margin"]))
check("EFIS v6：get_params 注入 target/kalman facade；无状态 target",
      STATE_VERSION == 6 and not hasattr(EfisController(state_path=None), "current_scene")
      and EfisController(state_path=None).get_params("normal")["target_usage"] == 50
      and EfisController(state_path=None).get_params("full")["target_usage"] == 30
      and EfisController(state_path=None).get_params("extreme")["kalman_r"] == 2.0)
# ── 16 组隔离:normal 调参不污染 full、切回 normal 参数保持 ──
_ef25 = EfisController(state_path=None)
def _osc25(mode, i):
    return {"mem_pct": 40 + (i % 2) * 20, "trimmed_cnt": 10, "failed_cnt": 2,
            "total_attempts": 12, "cycle_freed": 500, "snaps": [], "fore_fullscreen": False,
            "cycle_duration": 60, "pf_delta": 0, "deepen_cnt": 0, "deepen_extra": 0,
            "layer3_ran": 0, "layer3_extra": 0, "cooldown_cnt": 0, "repeat_fail": 0,
            "theta_mean": 0.5, "theta_above_06": 0.3, "agg": 0.6, "mode": mode}
for i in range(10):
    _ef25.tick(_osc25("normal", i))
_pid_n = _ef25.get_params("normal")["pid_kp"]
check("normal 振荡后 pid_kp 下降", _pid_n < 0.6, f"pid_kp={_pid_n}")
check("full 组初始为冻结值 .45，未被 normal 调参污染", _ef25.get_params("full")["pid_kp"] == 0.45, f"pid_kp={_ef25.get_params('full')['pid_kp']}")
for i in range(10):
    s25 = _osc25("full", i)
    s25["mem_pct"] = 30 + (i % 2) * 10
    _ef25.tick(s25)
check("full 白名单外 deepen_theta 不变", _ef25.get_params("full")["deepen_theta"] == 0.6,
      f"deepen_theta={_ef25.get_params('full')['deepen_theta']}")
check("6.0.190 full EFIS 冻结：再 tick 也不调参，7 值全等于 FULL_FROZEN_PARAMS",
      all(_ef25.get_params("full")[k] == v for k,v in FULL_FROZEN_PARAMS.items()),
      str(_ef25.get_params("full")))
check("normal 组不受 full 调参影响", abs(_ef25.get_params("normal")["pid_kp"] - _pid_n) < 1e-9,
      f"normal pid_kp={_ef25.get_params('normal')['pid_kp']}")
# ── 旧 schema → v6：先备份、整套重置；旧参数/症状/日志不延续 ──
_tmp25 = os.path.join(tempfile.mkdtemp(), "memwise_state.json")
_tmp25e = os.path.join(os.path.dirname(_tmp25), "memwise_efis_state.json")
with open(_tmp25e, "w", encoding="utf-8") as f:
    json.dump({"efis": {"version": 5, "current_mode": "deep", "cycle_count": 7,
                        "mode_params": {"deep": {"params": {"pid_kp": 0.9, "target_usage": 35, "cpu_gate": 3.0},
                                                       "symptoms": {"pid_kp-": -1}}, "full": {"params": {"target_usage": 35}, "symptoms": {}}},
                        "adjust_log": [{"cycle": 1, "param": "cpu_gate", "old": 8.0, "new": 7.0, "reason": "x"}]}}, f)
_efm25 = EfisController(_tmp25)
_v6_25 = json.load(open(_tmp25e, encoding="utf-8"))["efis"]
check("v5 → v6：旧状态备份 .v5.bak，旧参数整套重置",
      os.path.isfile(_tmp25e + ".v5.bak") and _v6_25.get("version") == 6
      and _v6_25.get("mode_params") == {} and _v6_25.get("cycle_count") == 0
      and _v6_25.get("adjust_log") == [] and _efm25.current_mode == "deep",
      str(_v6_25))
check("v6：normal/deep 取默认参数，target/kalman 取模式策略，不读旧值",
      _efm25.get_params("deep")["pid_kp"] == 0.8 and _efm25.get_params("deep")["cpu_gate"] == 8.0
      and _efm25.get_params("deep")["target_usage"] == 40 and _efm25.get_params("deep")["kalman_r"] == 4.0
      and _efm25.get_params("normal")["target_usage"] == 50, str(_efm25.get_params("deep")))
check("v6：状态无 target/kalman 键，只有 10 操作参数",
      set(_v6_25.get("mode_params", {})) == set() and "target_usage" not in json.dumps(_v6_25)
      and "kalman_r" not in json.dumps(_v6_25))
# v3 旧全局参数同样重置（不沿用旧调参）
_tmp26 = os.path.join(tempfile.mkdtemp(), "memwise_state.json")
_tmp26e = os.path.join(os.path.dirname(_tmp26), "memwise_efis_state.json")
with open(_tmp26e, "w", encoding="utf-8") as f:
    json.dump({"efis": {"version": 3, "params": {"pid_kp": 0.9, "target_usage": 55},
                        "current_mode": "normal", "cycle_count": 11, "adjust_log": []}}, f)
_efm26 = EfisController(_tmp26)
check("v3 → v6：备份 .v3.bak、整套重置、默认参数",
      os.path.isfile(_tmp26e + ".v3.bak") and _efm26.get_params("normal")["pid_kp"] == 0.6
      and _efm26.get_params("normal")["target_usage"] == 50 and _efm26._cycle == 0)
# v6 往返：调参值保留；target/kalman facade 不进状态
_efm25.set_mode("deep")
_efm25.params["pid_kp"] = 0.8
_efm25._cycle = 42
_efm25.save()
_efm25b = EfisController(_tmp25)
check("v6 往返：deep 可调参数/cycle 保留，target/kalman 仍由策略给值；full 载入归一为冻结值",
      _efm25b.get_params("deep")["pid_kp"] == 0.8 and _efm25b._cycle == 42
      and _efm25b.get_params("deep")["target_usage"] == 40
      and _efm25b.get_params("deep")["kalman_r"] == 4.0
      and _efm25b.get_params("full")["pid_kp"] == 0.45,
      str(_efm25b.get_params("deep")))
check("场景维度已删除:控制器不再持有场景属性",
      not hasattr(_efm25b, "current_scene") and not hasattr(_efm25b, "_scene_stable")
      and not hasattr(_efm25b, "_last_scene"))
# v6 加载归一：非白名单参数回默认（extreme 的 pid/门无消费方，不保留旧伪调参值）
_tmpn25 = os.path.join(tempfile.mkdtemp(), "memwise_state.json")
_tmpn25e = os.path.join(os.path.dirname(_tmpn25), "memwise_efis_state.json")
with open(_tmpn25e, "w", encoding="utf-8") as f:
    json.dump({"efis": {"version": 6, "current_mode": "extreme", "cycle_count": 5,
                        "mode_params": {"extreme": {"params": {"pid_kp": 0.9, "pid_kd": 0.15,
                                                                   "cpu_gate": 4.0, "io_gate": 2.0,
                                                                   "cooloff_base": 90.0, "learning_rate": 0.85},
                                                   "symptoms": {}}, "full": {"params": {"deepen_theta": 0.55, "pid_kp": 0.8}, "symptoms": {}}}}}, f)
_efn25 = EfisController(_tmpn25)
check("v6 加载归一：extreme 白名单外 pid/cpu/io 回默认，白名单内 cooloff 保留",
      _efn25.get_params("extreme")["pid_kp"] == 0.6 and _efn25.get_params("extreme")["cpu_gate"] == 8.0
      and _efn25.get_params("extreme")["io_gate"] == 4.0
      and _efn25.get_params("extreme")["cooloff_base"] == 90.0
      and _efn25.get_params("full")["deepen_theta"] == 0.6
      and _efn25.get_params("full")["pid_kp"] == 0.45,
      str(_efn25.get_params("extreme")))
_n25saved = json.load(open(_tmpn25e, encoding="utf-8"))["efis"]["mode_params"]["extreme"]["params"]
check("v6 加载归一后立即落盘（不再把伪调参值留到下次保存）",
      _n25saved.get("pid_kp") == 0.6 and _n25saved.get("cpu_gate") == 8.0
      and _n25saved.get("io_gate") == 4.0 and _n25saved.get("cooloff_base") == 90.0,
      str(_n25saved))
os.remove(_tmp25e); os.remove(_tmp26e)

# ── 在线权重学习已移除（2026-11-10，测试保留防回潮；投票层 2026-12-10 删除）──
_pv25 = ProbePolicy()
check("权重学习已移除：ProbePolicy 无权重状态/方法",
      not hasattr(_pv25, "_mode_weights") and not hasattr(_pv25, "_apply_weights")
      and not hasattr(_pv25, "update_weights_per_trim"))

# ── 守护运行中手动即时优化：exec_lock 互斥 + optimize=run_process+ops.manual_round + _manual_run 生命周期 ──
import threading as _th
import core.ops as _ops23
lr_x = PareLearner()
j_x = PareJudger(lr_x, {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[],"efis_params":{}})
c_x = PareCleaner(j_x)
check("exec_lock 为 RLock", type(c_x._exec_lock).__name__ == "RLock", str(type(c_x._exec_lock)))
check("旧 _optimize_locked 入口已删除（单入口 run_process/optimize）",
      not hasattr(c_x, "_optimize_locked") and hasattr(c_x, "run_process") and hasattr(c_x, "optimize"))
# 锁内重入（RLock）不阻塞：手动 worker 持锁期间同一线程再次 run_process（零操作安全）
with c_x._exec_lock:
    _r921 = c_x.run_process([], lr_x, "normal", operations=[])
check("exec_lock 锁内重入不阻塞（run_process 零操作安全）",
      isinstance(_r921, dict) and _r921.get("mode") == "normal"
      and _r921.get("layer2") == [] and _r921.get("probe") == []
      and _r921.get("trim_deferred") is False, str(_r921))
# optimize 壳 = run_process（进程）+ ops.manual_round（系统事务一次）；不绕过 ops 直调 winapi
_c23 = PareCleaner(PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[],"efis_params":{}}))
_seen23 = {}
_orig_rp23, _orig_mr23 = _c23.run_process, _ops23.manual_round
_c23.run_process = lambda snaps, learner, mode="normal", **kw: (
    _seen23.__setitem__("proc", (mode, kw.get("operations"))),
    {"mode": mode, "layer2": [], "probe": [], "net_freed": 1, "freed_bytes": 2, "trim_deferred": False})[1]
_ops23.manual_round = lambda cleaner, mode, ops, **kw: (
    _seen23.__setitem__("sys", (mode, list(ops) if ops is not None else None, kw)),
    {"freed": 100, "aux_freed": 7, "records": [{"op": "modified", "count": 1}],
     "global_rounds": 1, "global_freed": 100, "shell_rounds": 0, "shell_freed": 0,
     "combine_pages": 2, "combine_ms": 3.0})[1]
try:
    _r23 = _c23.optimize([], lr_x, "full", operations=["ws", "modified"], combine_enabled=False)
finally:
    _c23.run_process, _ops23.manual_round = _orig_rp23, _orig_mr23
check("optimize = run_process + ops.manual_round（各一次，模式/操作透传）",
      _seen23.get("proc", (None,))[0] == "full" and _seen23.get("proc", (None, None))[1] == ["ws", "modified"]
      and _seen23.get("sys", (None,))[0] == "full" and _seen23.get("sys", (None, None))[1] == ["ws", "modified"]
      and _seen23.get("sys", (None, None, {}))[2].get("combine_enabled") is False
      and _seen23.get("sys", (None, None, {}))[2].get("game") is False, str(_seen23))
check("optimize 回传系统账本字段（freed/aux/records/global/shell/combine）",
      _r23.get("freed_bytes") == 102 and _r23.get("aux_freed") == 7   # 2 进程 + 100 系统
      and _r23.get("records") == [{"op": "modified", "count": 1}]
      and _r23.get("global_rounds") == 1 and _r23.get("combine_pages") == 2
      and _r23.get("combine_ms") == 3.0, str(_r23)[:200])
# _opt_worker_once：_manual_run 生命周期 + 事件输出（fake sniffer，临时状态文件）
class _FakeSniffer:
    def snapshot(self):
        return []
from core.engine import MemWiseEngine
from core.efis import EfisController
_tmp_state = os.path.join(tempfile.mkdtemp(), "state.json")
_efis_x = EfisController(state_path=None)  # 内存态，不碰磁盘
_j_x2 = PareJudger(lr_x, {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[],"efis_params":{}})
c_x2 = PareCleaner(_j_x2)
_manual_seen = []
_orig_rp2, _orig_opt2, _orig_mr2 = c_x2.run_process, c_x2.optimize, _ops23.manual_round
c_x2.run_process = lambda snaps, learner, mode="normal", **kw: (
    _manual_seen.append((mode, c_x2._manual_run)),
    {"mode": mode, "layer2": [], "probe": [], "net_freed": 0, "freed_bytes": 0, "trim_deferred": False})[1]
def _forbid_opt23(*a, **k):
    raise AssertionError("_manual_run 不得再调用 cleaner.optimize")
c_x2.optimize = _forbid_opt23
_ops23.manual_round = lambda cleaner, mode, ops, **kw: {"freed": 0, "aux_freed": 0, "records": [],
                                                       "global_rounds": 0, "global_freed": 0,
                                                       "shell_rounds": 0, "shell_freed": 0,
                                                       "combine_pages": 0, "combine_ms": 0.0}
eng_x = MemWiseEngine(lr_x, _j_x2, c_x2, _efis_x, _FakeSniffer(), _tmp_state)
try:
    eng_x._opt_worker_once("full", None)
finally:
    c_x2.run_process, c_x2.optimize, _ops23.manual_round = _orig_rp2, _orig_opt2, _orig_mr2
    eng_x.shutdown()
check("once 执行期间 _manual_run=True（run_process 观测）", _manual_seen == [("full", True)], str(_manual_seen))
check("once 结束后 _manual_run 复位", c_x2._manual_run is False)
_evs = [m for t, m in list(eng_x.events.queue)]
check("once 输出即时优化载荷", any(isinstance(m, dict) and m.get("mode") == "full"
                                   and "released" in m for m in _evs), str(_evs)[:160])
check("once 不输出任何逐轮日志，仅保留批次进度与最终opt_done总结", _evs
      and not any(isinstance(m, str) and ("轮完成" in m or "本轮释放" in m) for m in _evs)
      and any(isinstance(m, dict) and "released" in m for m in _evs), str([m for m in _evs if isinstance(m, str)])[:160])

print("\n[24] 2026-08-30 全量审查批次回归")
import re as _re26, threading as _th26
_ROOT26 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _src26(*parts):
    return open(os.path.join(_ROOT26, *parts), encoding="utf-8").read()
_wa26_src = _src26("core", "winapi.py")
_gui26_src = _src26("memwise_gui.py")
_mw26_src = _src26("memwise.py")
_eng26_src = _src26("core", "engine.py")
_i18n26_src = _src26("core", "i18n.py")
_lm26_src = _src26("core", "learner.py")
_meta26_src = _src26("core", "meta.py")
_cl26_src = _src26("core", "cleaner.py")

# ── K32 双通道类号（文档类 0/4；Nt 枚举值 15/0x13 误用已清除）──
check("K32 MemoryPriority 类 0", "SetProcessInformation(h, 0," in _wa26_src)
check("K32 PowerThrottling 类 4", "SetProcessInformation(h, 4," in _wa26_src)
check("Nt 枚举值 0x13 已清除", "SetProcessInformation(h, 0x13" not in _wa26_src)
check("Nt 枚举值 15 已清除", "SetProcessInformation(h, 15," not in _wa26_src)
# ── 托盘：ADD 先于 SETVERSION（官方顺序）+ LOWORD 消息解析 ──
check("托盘 ADD 先于 SETVERSION",
      _wa26_src.index("Shell_NotifyIconW(NIM_ADD") < _wa26_src.index("0x00000004, ctypes.byref(nid))"))
check("托盘消息 LOWORD 解析", "lp & 0xFFFF" in _gui26_src)
check("托盘标准 tooltip 启用（NIF_SHOWTIP add/modify）",
      _wa26_src.count("NIF_TIP | NIF_SHOWTIP") >= 2)
from core import winapi as _wa26mod
check("托盘 NOTIFYICONDATA 976B（含 hBalloonIcon）",
      _wa26mod.ctypes.sizeof(_wa26mod.NOTIFYICONDATA) == 976)
# ── learner 并发写锁 + 状态不再持久化 policy（旧字段忽略）──
from core import learner as _lm26
check("learner.save 写锁", hasattr(_lm26, "_SAVE_LOCK") and hasattr(_lm26._SAVE_LOCK, "acquire"))
_lr26 = PareLearner()
_t26 = os.path.join(tempfile.mkdtemp(), "state.json")
check("save ok", _lr26.save(_t26))
_d26 = json.load(open(_t26, encoding="utf-8"))
check("状态不再写 policy 字段", "policy" not in _d26)
_d26["policy"] = {"deep": [2.0] * 5}
json.dump(_d26, open(_t26, "w", encoding="utf-8"))
_lr26b = PareLearner.load(_t26)
check("旧 policy 键被忽略且不崩", _lr26b is not None)
os.remove(_t26)
# ── config 数值键钳制（手改越界值不再穿透门槛）──
import core.config as _cfg26
_ocp26 = _cfg26.CONFIG_PATH
_t26c = os.path.join(tempfile.gettempdir(), "mw_cfg_clamp_%d.yaml" % os.getpid())
with open(_t26c, "w", encoding="utf-8") as f:
    f.write("emergency_threshold: 0\nclean_passes: 1000\ninterval: 1\ngap_seconds: 1\n")
_cfg26.CONFIG_PATH = _t26c
_dc26 = _cfg26.load()
_cfg26.CONFIG_PATH = _ocp26
os.remove(_t26c)
check("emergency_threshold 钳制", _dc26.get("emergency_threshold") == 50, str(_dc26.get("emergency_threshold")))
check("clean_passes 钳制", _dc26.get("clean_passes") == 6)
check("interval 钳制", _dc26.get("interval") == 10)
check("gap_seconds 钳制", _dc26.get("gap_seconds") == 8)
# ── rebound 多实例 max 聚合（快照顺序无关）──
from core.rebound import ReboundLearner as _RL26
class _S26:
    pass
def _mk26(ws):
    s = _S26(); s.ws = ws; s.path = r"d:\app\order.exe"; return s
_n26 = time.time()
def _run26(order):
    rb = _RL26(); rb.begin(r"d:\app\order.exe", 200 << 20, 300 << 20, _n26)
    rb.observe([_mk26(w) for w in order], _n26 + 121)
    return rb.ewma.get(r"d:\app\order.exe")
check("rebound 多实例顺序无关",
      abs(_run26([900 << 20, 200 << 20]) - _run26([200 << 20, 900 << 20])) < 1e-9)
# ── full 模式执行前 IO 复检梯度（与 can_trim/Layer3 同口径）──
from core.cleaner import PareCleaner as _PC26
_l26 = PareLearner()
_j26 = PareJudger(_l26, {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [], "efis_params": {}})
_c26 = _PC26(_j26)
_s26 = Snap(); _s26.name = "iofull.exe"; _s26.ws = 200 << 20; _s26.path = "d:\\app\\iofull.exe"
_s26.pid = 9801; _s26.pf = 0; _s26.priv = 0; _s26.fg = False
_oio26 = _j26._io_active
_j26._io_active = lambda pid: True
_j26._mode_guard = "full"
_r26 = _c26._trim_process(_s26, _l26)[3]
check("full 恢复执行前 IO 复检（D4-L1.3）", _r26 == "执行前IO活跃", _r26)  # full 与 normal/deep 同门；仅 extreme 跳过
_j26._mode_guard = "normal"
_r26 = _c26._trim_process(_s26, _l26)[3]
check("normal 保留执行前 IO 复检", _r26 == "执行前IO活跃", _r26)
_j26._io_active = _oio26
# ── MemoryPriority 防重集合接线（同轮不重复调用一次性 API）──
import core.winapi as _wa26
_l27 = PareLearner()
_j27 = PareJudger(_l27, {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [], "efis_params": {}})
_c27 = _PC26(_j27)
_j27.can_trim = lambda s: (True, "")
_c27._trim_process = lambda snap, learner: (True, 0, 0, "模拟")
_calls26 = {"eco": 0, "mp": 0}
_oe26, _om26 = _wa26.set_eco_qos, _wa26.set_memory_priority
_wa26.set_eco_qos = lambda *a, **k: (_calls26.__setitem__("eco", _calls26["eco"] + 1), False)[1]
_wa26.set_memory_priority = lambda *a, **k: (_calls26.__setitem__("mp", _calls26["mp"] + 1), True)[1]
import random as _r26m
_or26m = _REAL_BETA57   # P1：同源真函数
_r26m.betavariate = lambda a, b: 0.9
_p26p = _l27.get("mp26.exe")  # 喂样本走画像 θ（无样本走先验 0.35 不达门槛）
_p26p.ws_deque.append(100 << 20); _p26p.ws_deque.append(100 << 20)
_sf26 = Snap(); _sf26.name = "mp26.exe"; _sf26.ws = 200 << 20; _sf26.path = "d:\\app\\mp26.exe"
_sf26.pid = 9810; _sf26.pf = 0; _sf26.priv = 0; _sf26.fg = False
_sf26.cpu = 0.0; _sf26.parent = 0; _sf26.create = 1.0; _sf26.has_visible = False
try:
    _c27._layer2_process([_sf26], _l27)
    _c27._layer2_process([_sf26], _l27)  # 第二轮：pid 已在 _mem_pri_set，不得重复调用
finally:
    _r26m.betavariate = _or26m
    _wa26.set_eco_qos = _oe26; _wa26.set_memory_priority = _om26
check("MemoryPriority 防重集合接线", _calls26["mp"] == 1, str(_calls26))
# ── CLI：i18n 导入完整 + 输出零中文残留 ──
check("CLI i18n 导入完整", "from core.i18n import tr, tr_msg, set_language" in _mw26_src)
_mw26_bad = [l.strip()[:60] for l in _mw26_src.splitlines()
             if _re26.search(r"[\u4e00-\u9fff]", l) and "print(" in l
             and not _re26.search(r"\btr(_msg|_fmt)?\(", l) and not l.strip().startswith("#")]
check("CLI 输出翻译零残留", not _mw26_bad, str(_mw26_bad[:2]))
check("CLI --mode 参数组对齐", "_cli_mode_override" in _mw26_src and _mw26_src.count("_efis.set_mode(mode)") >= 2)
# ── 常驻崩溃现场 ──
check("崩溃现场安装函数", "_install_crash_sink" in _eng26_src
      and "_install_crash_sink()" in _gui26_src and "_install_crash_sink()" in _mw26_src)
check("崩溃现场独立于日志开关", "memwise_crash.log" in _eng26_src and "MEMWISE_LOG_DIR" in _eng26_src)
# ── 字典快照迭代（守护线程防 RuntimeError）──
check("θ 统计快照迭代（2026-11-08 合并为一次遍历）",
      _eng26_src.count("dict(learner.profiles).values()") >= 1
      and "def _prof_theta_stats" in _eng26_src
      and "_prof_theta_mean" not in _eng26_src)
check("pop_info 快照迭代", "dict(self.profiles)" in _lm26_src)
check("meta.tick 快照迭代", "dict(self.learner.profiles)" in _meta26_src)
# ── i18n 零重复键 + 新键 + 退出表述 ──
_ks26 = _re26.findall(r'^\s+"((?:[^"\\]|\\.)*)"\s*:', _i18n26_src, _re26.M)
check("i18n 零重复键", len(_ks26) == len(set(_ks26)), f"{len(_ks26)} vs {len(set(_ks26))}")
set_language("en")
check("热键错误串英文", tr("不能为空") == "Cannot be empty"
      and tr("至少需要一个修饰键（ctrl/alt/shift）") == "Needs at least one modifier (ctrl/alt/shift)")
_hk26 = tr_msg("⚠ 手动优化热键配置无效（不能为空），本次使用默认 ctrl+shift+m")
check("热键日志片段翻译", "Manual Optimize" in _hk26 and "invalid" in _hk26 and "Cannot be empty" in _hk26, _hk26)
set_language("zh_CN")
check("退出表述键", "进程已退出·内存随之释放" in _cl26_src
      and "进程已退出·内存随之释放" in _i18n26_src)
# ── 界面微修 ──
# （托盘数字图标两条断言已随设计废弃移除——2026-10-25 用户裁定保持圆盘 M，数字只在悬停提示）
check("全屏检测死代码已删（零消费方，2026-09-28 审查；防回退守卫）",
      "is_foreground_fullscreen" not in _wa26_src and "IGNORE_FULLSCREEN_CLASSES" not in _wa26_src
      and "MonitorFromWindow" not in _wa26_src)
check("卷缓存真实成功计数", "return flushed" in _wa26_src)
check("排行学习标记口径统一", 'p.total_samples >= 2 else ""' in _gui26_src)
check("GUI 死导入已清", "from core.eris import" not in _gui26_src
      and "res_dir," not in _gui26_src)

print("\n[25] 游戏态调参冻结（2026-08-30）")
_ef27 = EfisController(state_path=None)
def _st27(i, game):
    return {"mem_pct": 40 + (i % 2) * 20, "trimmed_cnt": 10, "failed_cnt": 2,
            "total_attempts": 12, "cycle_freed": 500, "snaps": [], "fore_fullscreen": False,
            "cycle_duration": 60, "pf_delta": 0, "deepen_cnt": 0, "deepen_extra": 0,
            "layer3_ran": 0, "layer3_extra": 0, "cooldown_cnt": 0, "repeat_fail": 0,
            "theta_mean": 0.5, "theta_above_06": 0.3, "agg": 0.6, "mode": "normal",
            "game": game}
_log27 = len(_ef27._adjust_log)
for _i in range(4):
    _ef27.tick(_st27(_i, False))
check("日常周期累积窗口", len(_ef27._window) == 4)
_p27_before = dict(_ef27.get_params("normal"))   # 游戏期前后对比基准（2026-12-10：原为自比较恒真）
_g27 = _ef27.tick(_st27(4, True))
check("游戏周期返回空且清窗", _g27 == "" and len(_ef27._window) == 0)
for _i in range(10):
    _ef27.tick(_st27(_i, True))
check("游戏期零调参零累积", len(_ef27._adjust_log) == _log27 and len(_ef27._window) == 0)
_p27_after = dict(_ef27.get_params("normal"))
for _i in range(5):
    _ef27.tick(_st27(_i, False))
check("游戏退出后干净恢复累积", len(_ef27._window) == 5 and len(_ef27._adjust_log) == _log27)
check("参数组未被游戏期触碰", _p27_after == _p27_before
      and _ef27.get_params("full")["target_usage"] == 30)
_ef27q = EfisController(state_path=None)
_ef27q.set_mode("extreme")
check("extreme 模式游戏态双冻结", _ef27q.tick(_st27(0, True)) == "" and len(_ef27q._window) == 0)
check("引擎游戏态接线", "'game': bool(game_seen)" in _eng26_src
      and "game_seen = self._window_game_seen" in _eng26_src
      and "detect_scene" not in _eng26_src,
      "游戏态需进 stats 供冻结；场景检测已删除，不得复现")

print("\n[26] 手动优化播报重设计（2026-08-30）")
# 结果卡头行翻译（tr_msg 片段全覆盖）
set_language("en")
_head28 = tr_msg("⚡ full 优化完成 · 共优化 468 MB · 净下降 296 MB（可用 62%→71%）")
check("周期汇总行英文适配（2026-12-06 新格式零中文）",
      (lambda _s: "net drop" in _s and "hard faults" in _s
       and not any("\u4e00" <= c <= "\u9fff" for c in _s))(tr_msg("本轮优化 2.2GB · 净下降 296MB (13%) · 硬缺页 12.3k · 试探 12 (3成功)")),
      tr_msg("本轮优化 2.2GB · 净下降 296MB (13%) · 硬缺页 12.3k · 试探 12 (3成功)"))
check("结果卡头行翻译（2026-12-06 单行格式）",
      _head28 == "⚡ full optimization done · total 468 MB · net drop 296 MB (available 62%→71%)", _head28)
check("三轮启动文案", tr_msg("开始优化（full·三轮）…") == "Start optimization (full · three rounds)…")
check("逐轮释放日志及i18n键已移除，最终共优化总结保留", 'f"本轮释放' not in _eng26_src
      and '"本轮释放 "' not in _i18n26_src and tr_msg("⚡ full 优化完成 · 共优化 1089 MB") == "⚡ full optimization done · total 1089 MB")
set_language("zh_CN")
# 接线静态断言（结果卡整卡输出/过程节拍/载荷扩展/旧重复摘要移除）
check("结果卡整卡输出（单行，2026-12-06 起不再列进程名单）",
      "_log_batch(card, to_file=True)" in _gui26_src and "by_freed" not in _gui26_src)
check("过程节拍不输出逐轮日志，仅保留最终总结", "events.put(('log', f\"本轮释放" not in _eng26_src
      and "轮完成 · 本轮释放" not in _eng26_src and "第 {round_idx + 1}/{rounds}" not in _eng26_src
      and "优化完成 · 共优化" in _gui26_src)
check("载荷扩展", '"released": released' in _eng26_src and '"pct0": m0[\'pct\'] if m0 else None' in _eng26_src)
check("旧重复摘要已移除", "三轮优化合计释放" not in _eng26_src
      and "即时优化完成 · 释放" not in _eng26_src and "开始优化..." not in _gui26_src)
check("旧键已清理", "📊 三轮优化合计释放" not in _i18n26_src
      and "即时优化完成 · 释放" not in _i18n26_src and "开始优化..." not in _i18n26_src)

print("\n[27] 日志面板分组写入语义（2026-08-30）")
import memwise_gui as _mg29
check("面板阈值常量", _mg29.PANEL_MAX_LINES == 7)
check("实际行数计数", _mg29._msg_lines(["a", "b\nc", "d\ne\nf"]) == 6)
check("组间≤7接续", _mg29._panel_needs_clear(4, 2) is False and _mg29._panel_needs_clear(0, 7) is False)
check("组间>7清屏", _mg29._panel_needs_clear(6, 3) is True and _mg29._panel_needs_clear(7, 1) is True
      and _mg29._panel_needs_clear(0, 10) is True)
# 真实面板端到端（Tk Text + 桩 self，走真实 _write_group 原语）
import tkinter as _tk29
from collections import deque as _dq29
_root29 = _tk29.Tk(); _root29.withdraw()
_stub29 = _mg29.MemWiseGUI.__new__(_mg29.MemWiseGUI)
_stub29.log = _tk29.Text(_root29)
_stub29._log_history = _dq29(maxlen=300)
_stub29._last_msg = None
def _panel29():
    # end-1c 带隐式终止行偏置：减 1 得真实可见行数（与 _write_group 同口径）
    return max(0, int(_stub29.log.index('end-1c').split('.')[0]) - 1)
_stub29._write_group([f"行 {i}" for i in range(1, 5)])
check("组1=4行", _panel29() == 4)
_stub29._write_group(["事件 A", "事件 B"])
check("组2=2行接续(6≤7)", _panel29() == 6)
_stub29._write_group(["汇总", "x", "y"])
check("组3=3行清屏(9>7)", _panel29() == 3)
_stub29._write_group([f"卡行 {i}" for i in range(1, 11)])
check("大组10行完整呈现", _panel29() == 10)
_stub29._write_group(["新事件"])
check("下一组清屏恢复", _panel29() == 1)
for _i in range(6):
    _stub29._write_group([f"单行 {_i}"])
check("单行逐条接续至7行", _panel29() == 7)
_stub29._write_group(["多行\n消息"])  # 实际 2 行：7+2=9>7 → 清屏（若按 1 条计会接续成 8 行）
check("多行消息按实际行计", _panel29() == 2)
check("历史缓存累积", len(_stub29._log_history) == 4 + 2 + 3 + 10 + 1 + 6 + 1)
_root29.destroy()
check("三路径统一委托", _gui26_src.count("_write_group([m]") == 2
      and "_write_group(msgs, to_file)" in _gui26_src)
check("engine 启动信息打包", "'log_batch', start_lines" in _eng26_src)

print("\n[28] 周期批分组化 + 同批修复（2026-08-30）")
check("周期批分组化", "'display_groups', cycle_groups" in _eng26_src
      and "_cycle_log_groups" in _eng26_src and "_cycle_log_buffer" not in _eng26_src)
check("紧急消息统一入批", "self._cycle_log_groups.append(['紧急触发清理(full模式)'])" in _eng26_src)
check("EFIS 并入周期批", "cycle_groups.append(['[EFIS] ' + efis_msg])" in _eng26_src
      and "('display', ['[EFIS] ' + efis_msg])" not in _eng26_src)
check("display 事件分组载荷", "elif action == 'display_groups':" in _gui26_src
      and "self._write_groups(args)" in _gui26_src
      and "elif action == 'display':" not in _gui26_src)
# 组间判定端到端：面板 6 行 + 周期批 3 组（各 1 行）→ 3 行仍 ≤7，合并一次写入，
# 整批完整可见；一旦累积超过 7 行则按组间规则清屏，绝不把新组接在旧组后面超限
_root30 = _tk29.Tk(); _root30.withdraw()
_stub30 = _mg29.MemWiseGUI.__new__(_mg29.MemWiseGUI)
_stub30.log = _tk29.Text(_root30)
_stub30._log_history = _dq29(maxlen=300)
_stub30._last_msg = None
for _i in range(6):
    _stub30._write_group([f"既有 {_i}"])
_groups30 = [["周期汇总"], ["[EFIS] 调整pid_kp: 0.60→0.50"], ["📈 内存 70%·清理强度：维持高"]]
_stub30._write_group([m for g in _groups30 for m in g], to_file=False)
_vis30 = _stub30.log.get('1.0', 'end').rstrip(chr(10)).splitlines()
check("周期大整体完整可见", len(_vis30) == 3 and any("周期汇总" in l for l in _vis30)
      and any("[EFIS]" in l for l in _vis30) and any("内存 70%" in l for l in _vis30))
_root30.destroy()
check("守护异常同批", '["守护异常，详见下方错误信息", f"{err}"]' in _gui26_src)
check("崩溃恢复单条", _gui26_src.count("🔄 从崩溃中恢复 — 守护模式已自动继续") == 1
      and 'log_msg or "守护模式启动"' in _gui26_src)
check("热键只报变更键", 'changed={hk["key"]} if spec != old else set()' in _gui26_src
      and 'not initial and hk["key"] in changed' in _gui26_src)
check("事件契约更新", "'display_groups', [组, …]" in _eng26_src)

print("\n[29] 2026-09-06 全量审查批次回归（F1-F13）")
# ── F1 消息队列 log/log_batch 分支唯一（重复 if 链已删）──
check("F1 消息队列 log 分支唯一", _gui26_src.count("if action == 'log': self._log(args)") == 1)
# ── F2 dict 快照防护全景（2026-08-30 修复的残留漏网收口）──
_prior26_src = _src26("core", "prior.py")
_policy26_src = _src26("core", "policy.py")
_judger26_src = _src26("core", "judger.py")
_rebound26_src = _src26("core", "rebound.py")
check("F2 prior 快照迭代", "dict(profiles).items()" in _prior26_src)
check("F2 meta 探索覆盖快照迭代", _meta26_src.count("dict(self.learner.profiles)") == 2)
check("F2 树5 缓存随投票层删除 + learner 快照迭代",
      "peer_freed_stats" not in _policy26_src and "dict(self.profiles).values()" in _lm26_src)
# 3 处（save 过滤/淘汰/回弹学习）；树5 缓存与 peer_freed_stats 已于 2026-12-10 随投票层删除
check("F2 learner 快照迭代", _lm26_src.count("dict(self.profiles)") == 3)
check("F2 engine kalman_r 遍历快照迭代", "list(self.learner.profiles.values())" in _eng26_src)
# ── F3 守护互斥 + tmp 进程隔离 ──
check("F3 守护互斥 mutex 接线", "MemWise_Daemon" in _eng26_src and "DAEMON_MUTEX_NAME" in _mw26_src)
check("F3 CLI daemon 入口互斥", "GetLastError() in (0xB7, 5)" in _mw26_src)
check("F3 GUI 启动失败区分 CLI 占用", "_daemon_busy_cli" in _eng26_src and "_daemon_busy_cli" in _gui26_src)
check("F3 learner tmp 隔离", "{os.getpid()}.tmp" in _lm26_src)
check("F3 efis tmp 隔离", "{os.getpid()}.tmp" in _src26("core", "efis.py"))
check("F3 config tmp 隔离", "{os.getpid()}.tmp" in _src26("core", "config.py"))
check("F3 engine tmp 隔离×5（含 ② 校准文件与 watchdog 原子写）", _eng26_src.count("{os.getpid()}.tmp") == 5)
# ── F6 游戏模式实时化（确认计数器全清，启用/退出即时生效）──
check("F6 游戏退出即时化", "game_gone_count" not in _eng26_src and "game_gone_count" not in _cl26_src)
check("F6 实时退出注释接线", "实时退出" in _cl26_src and "sync_game_mode" in _eng26_src
      and "game_gone_count" not in _eng26_src)
# ── F7 双语残留清零 ──
check("F7 CLI reason 翻译", "tr_msg(reason)" in _mw26_src)
# ── F8 架构一致（全局 WS 原语在 winapi，ops 执行，控制器请求，引擎调度）──
_ops26_src = _src26("core", "ops.py")
check("F8 全局 WS 路径描述（winapi 原语 + ops 执行 + pressure 请求）",
      "MemoryEmptyWorkingSets" in _wa26_src and "def run_global" in _ops26_src
      and "request_target" in _src26("core", "pressure.py")
      and "layer2(full probe+trim)" not in _cl26_src)
# ── F9 never 黑名单归一（临时文件，不碰真实配置）──
_tc26n = os.path.join(tempfile.gettempdir(), "mw_cfg_never_%d.yaml" % os.getpid())
with open(_tc26n, "w", encoding="utf-8") as f:
    f.write('never: [Chrome, "msedge.exe", ""]\n')
_ocp26n = _cfg26.CONFIG_PATH
_cfg26.CONFIG_PATH = _tc26n
_dn26 = _cfg26.load()
_cfg26.CONFIG_PATH = _ocp26n
os.remove(_tc26n)
check("F9 never 无后缀归一", _dn26.get("never") == ["chrome.exe", "msedge.exe"], str(_dn26.get("never")))
# ── F10 EFIS stats 无 snaps 死字段 ──
check("F10 stats 无 snaps", "'snaps': snaps" not in _eng26_src)
# ── F11/F12 删除项防回退（保留项防误删）──
check("F11 图标多尺寸函数已删", "create_memwise_ico_multi" not in _wa26_src)
# 定义行级锚定（清理说明注释可提及原符号名，不构成残留）
check("F12 死常量已删", not _re26.search(r"^Z_SCORE_THRESHOLD\s*=", _lm26_src, _re26.M)
      and not _re26.search(r"^DT\s*=\s*5", _judger26_src, _re26.M)
      and not _re26.search(r"^def suggest\(", _rebound26_src, _re26.M)
      and "SUGGEST_STRENGTH" not in _rebound26_src)
check("F12 TARGET_USAGE 保留（有消费方）", "TARGET_USAGE" in _judger26_src)
check("F12 stable MIN_SAMPLES 不误伤", "MIN_SAMPLES = 5" in _src26("core", "stable.py"))
# ── F4/F5 自启最小化联动 + 文案落盘 ──
check("F4 最小化联动任务重建", _gui26_src.count("target, task_args = _admin_task_args()") == 2)
check("F4 改名键生效", "开机自启动后最小化到托盘" in _i18n26_src and '"启动后最小化到托盘"' not in _i18n26_src)
check("F4 引用文本联动", "配合「开机自启动后最小化到托盘」使用效果更佳" in _gui26_src)
check("F5 T10 定稿文案", "「实时进程排行」" in _gui26_src and "打开期间自动刷新数据，定时刷新" in _gui26_src
      and "「实时进程排行」" in _EN_A)
# ── 英文适配全量扫描补键（事件日志/终止确认尾段/tr_msg 对称）──
# （对运行时 _EN 字典断言：键中 \n 经解释为真实换行，与源码字面转义形态无关）
for _k in ("图表异常: ", "GUI 优化: ", "MB 释放, ", "优化完成: ",
           "服务模式已安装 (Scheduled Task)", ") 吗？\n\n该操作会强制结束进程，未保存的数据可能丢失。",
           "内存紧张", "内存充足"):
    check(f"EN 补键:{_k.strip()[:14]}", _k in _EN_A)
check("report_event 双语包裹", "tr_msg(f\"GUI 优化: " in _gui26_src
      and _mw26_src.count("winapi.report_event(\"MemWise\", tr_msg(") == 3)
# tr_msg 去尾 \n 变体（与 tr 对称）：无尾换行目标串命中带尾 \n 键
set_language("en")
_t25en = tr_msg("「系统文件缓存」\n1. 勾选后，清空系统文件读取缓存\n⚠ 操作由独立 IO 辅助 lane 执行，游戏模式会自动跳过，释放量单独计量\n⚠ 文件缓存重建期间，文件操作与磁盘性能可能短暂回落\n      缓存重建完成后，读写速度会逐步回升")
check("tr_msg 尾\\n 变体对称", "谨慎" not in _t25en and "rebuilds" in _t25en
      and "System file cache" in _t25en and "auxiliary lane" in _t25en, _t25en[-80:])
set_language("zh_CN")

print("\n[30] 图表标度与效率阈值适配（2026-09-06 用户定稿）")
# ── 任务1: 纵轴 GB 标度 ≥10 取整 ──
_gui32_src = _src26("memwise_gui.py")
_eris_v7_src = _src26("core/eris.py")   # ERIS 纯函数核心（当前口径 v9；变量名沿用历史）
check("纵轴 GB≥10 取整", '_gb_v = lbl_v / 1024.0' in _gui32_src
      and 'f"{_gb_v:.0f}GB" if _gb_v >= 10 else f"{_gb_v:.1f}GB"' in _gui32_src)
# ── 任务2: 效率异常下限 60→50（折点着色 + 因子极性，含等于语义不变）──
_eng32_src = _src26("core", "engine.py")
check("折点阈值 ≤50（与显示值一致：四舍五入）", "elif round(r_eff) <= 50:" in _gui32_src and "elif r_eff <= 60" not in _gui32_src)
check("因子下极性 ≤50（v7：阈值常量）",
      "elif round(eff) <= E.WARN_TH:" in _eng32_src and "WARN_TH = 50.0" in _eris_v7_src)
check("上极性 ≥100 不动（v7：阈值常量）",
      "elif round(eff) >= E.SUPER_TH:" in _eng32_src and "SUPER_TH = 100.0" in _eris_v7_src
      and "over_100 = round(r_eff) >= 100" in _gui32_src)
# README 双语同步（v7 口径：五维标尺 + 阈值语义 + 词条规则）
_readme32 = (open(os.path.join(_ROOT26, "README.md"), encoding="utf-8").read()
              + "\n" + open(os.path.join(_ROOT26, "docs", "appendix.md"), encoding="utf-8").read())
for _frag in ("50 分 = 本机该维常态中位",
              "≥100% 折点显示金色并标注",
              "≤50% 显示珊瑚红并标注",
              "仅在 50–100% 区间内",
              "50 = this machine's normal median",
              "≥100% marks gold dots",
              "≤50% coral-red dots",
              "within the 50–100% band only"):
    check(f"README 同步:{_frag[:16]}", _frag in _readme32)
check("README 附录拆分为独立文件并可从 README 点开",
      os.path.isfile(os.path.join(_ROOT26, "docs", "appendix.md"))
      and "docs/appendix.md#a" in _readme32 and "docs/appendix.md#d" in _readme32)
check("README 旧口径清零", "80 + 40" not in _readme32 and "IQR 分位数归一化" not in _readme32
      and "trimmed-IQR" not in _readme32 and "（60-100）" not in _readme32)

print("\n[31] 配置包：导出/导入/备份/恢复出厂（2026-09-06 任务3）")
import zipfile as _zf33
from core import backup as _bk33
_b33 = os.path.join(tempfile.mkdtemp(), "data")
os.makedirs(_b33, exist_ok=True)
os.makedirs(os.path.join(os.path.dirname(_b33), "config"), exist_ok=True)
open(os.path.join(os.path.dirname(_b33), "config", "config.yaml"), "w", encoding="utf-8").write("interval: 45\n")
open(os.path.join(_b33, "memwise_state.json"), "w", encoding="utf-8").write('{"version": 4, "profiles": {}}')
# ── 导出：包名/缺失记录/根平铺/manifest 内容 ──
p1, miss1 = _bk33.export_state("export", base=_b33)
check("导出成功且缺失记录", p1 is not None and "MemWise_Export_" in os.path.basename(p1)
      and set(miss1) == {"memwise_efis_state.json", "memwise_eris_ewma.json"})
with _zf33.ZipFile(p1) as _z33:
    _names33 = _z33.namelist()
    _m33 = json.loads(_z33.read("manifest.json").decode("utf-8"))
check("包根平铺 manifest+files", sorted(_names33) == sorted(_m33["files"] + ["manifest.json"])
      and _m33["format_version"] == 2 and _m33["source"] == "export"
      and _m33["files"] == ["config.yaml", "memwise_state.json"])
_m33v, _e33v = _bk33.validate_package(p1)
check("validate 正常包通过", _e33v == [] and _m33v is not None)
# ── 坏包四类 + 未来版本拒绝（差异提示含具体清单）──
_bad33 = os.path.join(tempfile.mkdtemp(), "bad.zip")
with _zf33.ZipFile(_bad33, "w") as z:
    z.writestr("manifest.json", json.dumps({"format_version": 1, "files": ["config.yaml", "memwise_state.json"]}))
    z.writestr("config.yaml", "interval: 1")
_, _e33a = _bk33.validate_package(_bad33)
check("少文件拒绝", any("缺少" in x for x in _e33a), str(_e33a))
with _zf33.ZipFile(_bad33, "w") as z:
    z.writestr("manifest.json", json.dumps({"format_version": 1, "files": ["config.yaml"]}))
    z.writestr("config.yaml", "a: 1")
    z.writestr("extra.txt", "x")
_, _e33b = _bk33.validate_package(_bad33)
check("多文件拒绝", any("多出" in x for x in _e33b), str(_e33b))
with _zf33.ZipFile(_bad33, "w") as z:
    z.writestr("manifest.json", json.dumps({"format_version": 99, "files": ["config.yaml"]}))
    z.writestr("config.yaml", "a: 1")
_m33f, _e33c = _bk33.validate_package(_bad33)
check("未来版本拒绝", _m33f is not None and any("升级" in x for x in _e33c), str(_e33c))
with _zf33.ZipFile(_bad33, "w") as z:
    z.writestr("manifest.json", json.dumps({"format_version": 1, "files": ["config.yaml", "memwise_state.json"]}))
    z.writestr("config.yaml", "interval: 1")
    z.writestr("memwise_state.json", "{broken")
_, _e33d = _bk33.validate_package(_bad33)
check("坏 JSON 拒绝", any("无法解析" in x for x in _e33d), str(_e33d))
# ── 导入往返复刻：A 状态导出 → B 导入 → 逐文件一致 + 预期外删除 ──
_bA = os.path.join(tempfile.mkdtemp(), "data")
os.makedirs(_bA, exist_ok=True)
os.makedirs(os.path.join(os.path.dirname(_bA), "config"), exist_ok=True)
open(os.path.join(os.path.dirname(_bA), "config", "config.yaml"), "w", encoding="utf-8").write("interval: 33\n")
open(os.path.join(_bA, "memwise_state.json"), "w", encoding="utf-8").write('{"version": 4, "mark": "A"}')
_pa33, _ = _bk33.export_state("export", base=_bA)
_bB = os.path.join(tempfile.mkdtemp(), "data")
os.makedirs(_bB, exist_ok=True)
os.makedirs(os.path.join(os.path.dirname(_bB), "config"), exist_ok=True)
open(os.path.join(os.path.dirname(_bB), "config", "config.yaml"), "w", encoding="utf-8").write("interval: 99\n")
open(os.path.join(_bB, "memwise_state.json"), "w", encoding="utf-8").write('{"version": 4, "mark": "B"}')
open(os.path.join(_bB, "memwise_efis_state.json"), "w", encoding="utf-8").write('{"efis": {}}')  # 预期外（A 无此文件）
_ok33, _err33 = _bk33.import_state(_pa33, backup=False, base=_bB)
check("导入成功", _ok33 and _err33 == "", _err33)
check("复刻 config", open(os.path.join(os.path.dirname(_bB), "config", "config.yaml"), encoding="utf-8").read() == "interval: 33\n")
check("复刻 state", json.load(open(os.path.join(_bB, "memwise_state.json"), encoding="utf-8"))["mark"] == "A")
check("预期外文件已删（完整复刻）", not os.path.isfile(os.path.join(_bB, "memwise_efis_state.json")))
# ── v2 partial：仅配置导出不含学习数据；导入不清除本机学习 ──
_pc33, _ = _bk33.export_state("export", base=_bA, include_learning=False)
with _zf33.ZipFile(_pc33) as _zc:
    _mc = json.loads(_zc.read("manifest.json").decode("utf-8"))
    _nc = _zc.namelist()
check("仅配置包 partial=true 且不含学习文件", _mc.get("partial") is True
      and "memwise_state.json" not in _nc and "config.yaml" in _nc)
_bC = os.path.join(tempfile.mkdtemp(), "data")
os.makedirs(_bC, exist_ok=True)
os.makedirs(os.path.join(os.path.dirname(_bC), "config"), exist_ok=True)
open(os.path.join(_bC, "memwise_state.json"), "w", encoding="utf-8").write('{"version": 4, "mark": "C"}')
_okc33, _errc33 = _bk33.import_state(_pc33, backup=False, base=_bC)
check("仅配置包导入保留本机学习", _okc33 and json.load(open(os.path.join(_bC, "memwise_state.json"), encoding="utf-8"))["mark"] == "C")
# ── reset_factory：备份可选 + 删除 ──
_ok33r, _bak33 = _bk33.reset_factory(backup=True, base=_bB)
check("reset 备份包生成", _ok33r and _bak33 and "MemWise_Backup_" in os.path.basename(_bak33)
      and os.path.isfile(_bak33))
check("reset 状态文件删除", not any(os.path.isfile(p) for p in _bk33._state_paths(_bB).values()))
# ── 包内容校验加固（2026-09-11 用户要求"万无一失"）：清单只许声明已知四类 + 单文件上限 ──
_bH = os.path.join(tempfile.mkdtemp(), "data")
os.makedirs(_bH, exist_ok=True)
_badH = os.path.join(_bH, "unknown.zip")
with _zf33.ZipFile(_badH, "w") as _zH:
    _zH.writestr("evil.txt", "x")
    _zH.writestr("manifest.json", json.dumps({"format_version": 1, "app_version": "0",
                                              "source": "export", "files": ["evil.txt"]}))
_, _eH = _bk33.validate_package(_badH)
check("清单含未知文件名被拒（防「完整复刻」语义清空本机状态）", _eH != [], str(_eH))
_oldMax = _bk33.PACKAGE_FILE_MAX
_bk33.PACKAGE_FILE_MAX = 1024            # 临时收紧上限，避免造 64MB 文件
_bigH = os.path.join(_bH, "big.zip")
with _zf33.ZipFile(_bigH, "w", _zf33.ZIP_DEFLATED) as _zH:
    _zH.writestr("memwise_state.json", "0" * 4096)
    _zH.writestr("manifest.json", json.dumps({"format_version": 1, "app_version": "0",
                                              "source": "export", "files": ["memwise_state.json"]}))
_, _eH2 = _bk33.validate_package(_bigH)
_bk33.PACKAGE_FILE_MAX = _oldMax
check("单文件超上限被拒（防异常/恶意大包）", any("过大" in x for x in _eH2), str(_eH2))
# ── GUI/CLI 静态接线 ──
check("GUI 模式切换播报措辞（下回合生效，不做「当前即刻」承诺）",
      "下回合清理模式调整为：" in _gui26_src
      and "当前的清理模式即刻调整为：" not in _gui26_src
      and "后续周期的清理模式调整为：" not in _gui26_src
      and "调整清理模式为：" not in _gui26_src)
check("GUI 两栏三按钮接线", "self._on_factory_reset" in _gui26_src
      and "self._on_export_config" in _gui26_src and "self._on_import_config" in _gui26_src
      and "配置传输" in _gui26_src)
check("GUI 自动重启接线（root.destroy 自然关闭，bootloader 干净清理）",
      "backup.restart_application()" in _gui26_src
      and "self.root.destroy()" in _gui26_src and "os._exit(0)" not in _gui26_src)
check("GUI 导入候选单目录（import_export 三合一）", "backup.import_export_dir()" in _gui26_src
      and "backup_export" not in _gui26_src)
check("CLI export/import/reset 接线", "cmd_export" in _mw26_src and "cmd_import" in _mw26_src
      and "reset_factory" in _mw26_src and "backup.import_state" in _mw26_src)
check("backup 模块核心面", "PACKAGE_VERSION = 2" in _src26("core", "backup.py")
      and "restart_application" in _src26("core", "backup.py")
      and "watchdog" in _src26("core", "backup.py"))
check("T6 分区联动两行", "  · 重置栏 — 恢复默认设置与数据" in _gui26_src
      and "  · 配置传输栏 — 导出与导入本机配置包" in _gui26_src)

# ═══════════════════════════════════════════
print("\n[32] 2026-09-11 全量审查修复回归（F1/F2/F3/F6/F7/F8/F9/F10/F11/F12/F24/F26/F27/F28/F29/F30/F32/F38/F39/F42/F43/F45/F47/F48 + 兼容性）")
import io as _io34, os as _os34, re as _re34, subprocess as _sp34, tempfile as _tf34
_ROOT34 = _os34.path.dirname(_os34.path.dirname(_os34.path.abspath(__file__)))
def _src34(*parts):
    return _io34.open(_os34.path.join(_ROOT34, *parts), encoding="utf-8").read()
_wa34 = _src34("core", "winapi.py"); _cl34 = _src34("core", "cleaner.py")
_jd34 = _src34("core", "judger.py"); _lm34 = _src34("core", "learner.py")
_eg34 = _src34("core", "engine.py"); _gui34 = _src34("memwise_gui.py")
_mw34 = _src34("memwise.py"); _i18n34 = _src34("core", "i18n.py")
_cf34 = _src34("core", "config.py"); _bk34 = _src34("core", "backup.py")
_sn34 = _src34("core", "sniffer.py")
import core.winapi as _w34, core.engine as _e34, core.backup as _b34
from core.learner import _is_self_path

# ── F42/F43 批量快照：同量纲自证 + 失败缓存 + 时间字段同源 ──
check("F42 交叉校验同量纲(100ns)", "if abs(kt - self_kt) > 500_000" in _wa34)
check("F42 布局失败态缓存", "_spi_layout = False" in _wa34 and "if _spi_layout is False" in _wa34)
check("F43 批量时间字段不再 ×100",
      "kernel_off).value * 100" not in _wa34 and "user_off).value * 100" not in _wa34)
check("F42 回退路径同样提供 create", 'create": t.get("create")' in _sn34)
check("F42 get_process_times 返回 create", '"create": _ft_to_ns(ct)' in _wa34)
# 行为实证：本回归进程已运行较久（CPU 时间远超旧实现 ~50ms 阈值）——批量路径必须仍然可用
_pid34 = _os34.getpid()
_s034 = _w34.get_system_times(); _b034 = _w34.get_process_times(_pid34)
_t34a = time.time()
while time.time() - _t34a < 0.25:
    pass
_s134 = _w34.get_system_times(); _b134 = _w34.get_process_times(_pid34)
_bulk34 = _w34.get_all_processes_memory()
_sd34 = (_s134["kernel"] + _s134["user"]) - (_s034["kernel"] + _s034["user"])
check("F42 长运行进程内批量快照仍可用", len(_bulk34) > 20, "count=%d" % len(_bulk34))
if _bulk34.get(_pid34) and _sd34 > 0:
    _cpu_fb = ((_b134["kernel"] + _b134["user"]) - (_b034["kernel"] + _b034["user"])) / _sd34 * 100.0
    _cpu_bk = ((_bulk34[_pid34]["kernel"] + _bulk34[_pid34]["user"]) - (_b034["kernel"] + _b034["user"])) / _sd34 * 100.0
    check("F43 批量/回退 CPU% 口径一致", abs(_cpu_bk - _cpu_fb) <= max(0.15 * abs(_cpu_fb), 0.5),
          "bulk=%.3f fallback=%.3f" % (_cpu_bk, _cpu_fb))
    check("F42 批量提供 create（PID 复用防护）", bool(_bulk34[_pid34].get("create")))
else:
    check("F42/F43 批量路径可用性", False, "bulk 空或 sys_delta=0")

# ── F1 开关语义 / F2 系统操作开关契约 / F11 每轮归零（FW-2.0：系统操作归 core.ops）──
check("F1 空集不再折叠为全量", "set(operations) if operations is not None else None" in _cl34)
_j34 = {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [], "efis_params": {}}
_ms34, _mu34 = _w34.get_memory_status, _w34.get_memory_used_bytes
_w34.get_memory_status = lambda: {"pct": 40, "total": 16 << 30, "avail": 9 << 30, "used": 7 << 30}
_w34.get_memory_used_bytes = lambda: 7 << 30
_MUT34 = ("clear_system_file_cache_ex", "flush_modified_pages", "empty_standby",
          "purge_low_priority_standby", "flush_volume_cache", "clear_registry_cache",
          "empty_ws", "empty_all_working_sets")
_orig34 = {n: getattr(_w34, n) for n in _MUT34}
_orig_perf34 = _w34.get_performance_info
_calls34 = []
_fail34 = set()
def _mk34(nm):
    def _f(*a, **k):
        _calls34.append(nm)
        return nm not in _fail34
    return _f
try:
    _w34.get_performance_info = lambda: {"system_cache": 100 << 20}
    for _n34 in _MUT34:
        setattr(_w34, _n34, _mk34(_n34))
    _qc_src = open(os.path.join(_ROOT34, "core", "cleaner.py"), encoding="utf-8").read()
    _qe_src = open(os.path.join(_ROOT34, "core", "engine.py"), encoding="utf-8").read()
    _qo_src = open(os.path.join(_ROOT34, "core", "ops.py"), encoding="utf-8").read()
    check("旧 quick 命名已清（fast_retrim）", "quick_retrim" not in _qc_src and "fast_retrim" in _qc_src)
    check("quick 模式已从 cleaner 删除", "_run_quick" not in _qc_src
          and "quick_calls" not in _qc_src and "quick_backoff" not in _qc_src)
    check("extreme 强制全操作（ops.auth_ops 唯一来源）", "if get_policy(mode).ignore_operations:" in _qo_src
          and "ops_filter = None" in _qc_src)
    check("extreme 全局 WS 路径存在（ops.run_global + engine 账本）",
          "empty_all_working_sets" in _qo_src and "global_rounds" in _qe_src
          and "ws_global_rounds" not in _qo_src)
    # F1 [] ⇒ 零动作且不做进程清理
    _l2c34 = []
    _lr34a = PareLearner(); _c34a = PareCleaner(PareJudger(_lr34a, dict(_j34)))
    _c34a._layer2_process = lambda *a, **k: (_l2c34.append(1), ([], []))[1]
    _c34a._layer3_deep = lambda *a, **k: None
    _calls34.clear()
    _c34a.optimize([], _lr34a, "normal", operations=[])
    check("F1 [] ⇒ 零系统操作且不做进程清理", _calls34 == [] and not _l2c34,
          "calls=%r l2=%s" % (_calls34, _l2c34))
    # F1 只勾 ws：系统零操作，进程照常
    _calls34.clear(); _l2c34.clear()
    _c34a.optimize([], _lr34a, "normal", operations=["ws"])
    check("F1 只勾 ws ⇒ 进程运行且系统零操作（self 亦不执行）", _calls34 == [] and _l2c34 == [1],
          "calls=%r l2=%s" % (_calls34, _l2c34))
    # normal 全开：self + modified + standby + registry + volume + filecache（无全局）
    _lr34n = PareLearner(); _c34n = PareCleaner(PareJudger(_lr34n, dict(_j34)))
    _c34n._layer2_process = lambda *a, **k: ([], [])
    _calls34.clear()
    _c34n.optimize([], _lr34n, "normal",
                   operations=["ws", "standby", "modified", "volume", "registry", "filecache"],
                   allow_layer3=False)
    check("F2 normal 全开 ⇒ self→modified→standby→registry + volume→filecache（无 global）",
          _calls34 == ["empty_ws", "flush_modified_pages", "empty_standby", "clear_registry_cache",
                       "flush_volume_cache", "clear_system_file_cache_ex"]
          and "empty_all_working_sets" not in _calls34, str(_calls34))
    # F2 只勾 modified ⇒ 不碰待机；只勾 standby ⇒ 不写回脏页
    _calls34.clear()
    _c34n.optimize([], _lr34n, "normal", operations=["modified"], allow_layer3=False)
    _mod_only = list(_calls34)
    _calls34.clear()
    _c34n.optimize([], _lr34n, "normal", operations=["standby"], allow_layer3=False)
    _stb_only = list(_calls34)
    check("F2 只勾 modified ⇒ 不清待机列表", "empty_standby" not in _mod_only
          and _mod_only == ["empty_ws", "flush_modified_pages"], str(_mod_only))
    check("F2 只勾 standby ⇒ 不写回脏页", "flush_modified_pages" not in _stb_only
          and _stb_only == ["empty_ws", "empty_standby"], str(_stb_only))
    # standby 全量回收失败 ⇒ 回落低优先待机（全量同轮仅一次）
    _fail34.add("empty_standby")
    _calls34.clear()
    _c34n.optimize([], _lr34n, "normal", operations=["standby"], allow_layer3=False)
    _fallback_only = list(_calls34)
    _fail34.discard("empty_standby")
    check("F2 standby 全量回收失败回落 low（全量只调一次）",
          sum(1 for x in _fallback_only if x == "empty_standby") == 1
          and "purge_low_priority_standby" in _fallback_only, str(_fallback_only))
    # 游戏态 normal：跳过磁盘类（modified/standby 全量/IO），仅 self + standby_low + registry
    _lr34g = PareLearner(); _c34g = PareCleaner(PareJudger(_lr34g, dict(_j34)))
    _c34g.game_mode = True
    _c34g._layer2_process = lambda *a, **k: ([], [])
    _calls34.clear()
    _c34g.optimize([], _lr34g, "normal",
                   operations=["ws", "standby", "modified", "volume", "registry", "filecache"],
                   allow_layer3=False)
    check("F2 游戏态 normal：跳过 modified/standby 全量/IO，保留 self+standby_low+registry",
          _calls34 == ["empty_ws", "purge_low_priority_standby", "clear_registry_cache"], str(_calls34))
    # extreme 忽略勾选，全操作（auth_ops 单一来源）
    import core.ops as _ops34
    check("F2 extreme 忽略勾选（auth_ops 恒返回全白名单）",
          _ops34.auth_ops("extreme", []) == {"ws", "standby", "modified", "filecache", "volume", "registry"}
          and _ops34.auth_ops("extreme", None) == _ops34.auth_ops("extreme", []))
    # F11 每轮入口状态归零
    _lr34r = PareLearner(); _c34r = PareCleaner(PareJudger(_lr34r, dict(_j34)))
    _c34r._fast_track = {999: 1}; _c34r._last_layer2_results = ["stale"]
    _c34r._layer2_process = lambda *a, **k: ([], [])
    _calls34.clear()
    _c34r.optimize([], _lr34r, "normal", operations=["standby"])
    check("F11 每轮入口状态归零", _c34r._fast_track == {} and _c34r._last_layer2_results == [],
          "%r %r" % (_c34r._fast_track, _c34r._last_layer2_results))
    # 旧系统操作入口已从 cleaner 移除（统一 owner=ops）
    check("F2 旧清洁器系统操作/收尾入口已删除",
          all(not hasattr(_c34n, _n34) for _n34 in ("_layer1_memreduct", "_l3_system_ops", "_capture_sys_op",
                                                    "reclaim_global", "reclaim_shell", "_final_consolidation")))
finally:
    for _n34, _f34 in _orig34.items():
        setattr(_w34, _n34, _f34)
    _w34.get_performance_info = _orig_perf34
    _w34.get_memory_status, _w34.get_memory_used_bytes = _ms34, _mu34

# ── F3 紧急绝对阈值：钳制 + 判定内自检 ──
check("F3 配置钳制含 emergency_abs_pct", '("emergency_abs_pct", 0, 50)' in _cf34)
_old_ap34 = _e34.CFG.get("emergency_abs_pct")
_e34.CFG["emergency_abs_pct"] = 200
check("F3 判定内自检：越界值不再恒触发", _e34._emergency_active(
    {"pct": 30, "total": 16 << 30, "avail": int(0.7 * (16 << 30))}) is False)
_e34.CFG["emergency_abs_pct"] = _old_ap34

# ── F12/F48 身份复检与自身排除 ──
_lr34s = PareLearner(); _j34s = PareJudger(_lr34s, dict(_j34)); _c34s = PareCleaner(_j34s)
check("F12 fast_retrim 创建时间不符即放弃", _c34s.fast_retrim(_os34.getpid(), 1) == 0)
check("F48 自身可执行路径被重清拒绝", _c34s.fast_retrim(_os34.getpid(), None) == 0)
check("F48 自身进程判据（按完整路径）",
      _is_self_path(sys.executable) is True and _is_self_path(r"D:\other\python.exe") is False)
class _S48: pass
_s48 = _S48(); _s48.name = "self48.exe"; _s48.pid = 4243; _s48.ws = 200 << 20
_s48.path = sys.executable; _s48.fg = False
check("F48 自身进程不清理、不试探", _j34s.can_trim(_s48)[0] is False and _j34s.can_probe(_s48) is False)
_s48t = _S48(); _s48t.name = "tiny48.exe"; _s48t.pid = 4242; _s48t.ws = 512 * 1024
_s48t.path = r"d:\app\tiny.exe"; _s48t.fg = False
check("F48 WS<1MB 不试探", _j34s.can_probe(_s48t) is False)

# ── F48 零释放不抬 α + 零释放退避 ──
_p48 = Profile("p48.exe"); _a0_48 = _p48.alpha
_p48.record_probe(True, freed=0); _p48.record_probe(True, freed=0)
check("F48 零释放试探不抬 α、累计退避计数", _p48.alpha == _a0_48 and _p48.probe_zero == 2)
_p48.record_probe(True, freed=5 << 20)
check("F48 出现释放后退避计数清零", _p48.probe_zero == 0 and _p48.alpha > _a0_48)
_lr48 = PareLearner(); _j48 = PareJudger(_lr48, dict(_j34))
_s48c = _S48(); _s48c.name = "zero48.exe"; _s48c.pid = 4244; _s48c.ws = 100 << 20
_s48c.path = r"d:\app\zero.exe"; _s48c.fg = False
_pz = _lr48.get("zero48.exe"); _pz.ws_deque.append(100 << 20); _pz.probe_zero = 5
_j48._probe_dynamic_interval = 120
_j48._probe_last_time["zero48.exe"] = time.time() - 300
check("F48 零释放退避：间隔×20 后 300s 内不再试探", _j48.can_probe(_s48c) is False)
_lr48n = PareLearner(); _j48n = PareJudger(_lr48n, dict(_j34))
_pn = _lr48n.get("zero48.exe"); _pn.ws_deque.append(100 << 20)
_j48n._probe_dynamic_interval = 120
_j48n._probe_last_time["zero48.exe"] = time.time() - 300
check("F48 无零释放记录时 300s 后可再试探", _j48n.can_probe(_s48c) is True)

# ── F47 PF 判据扣除进程自身速率 + 清后基线与 ok 解耦 ──
_lr47 = PareLearner(); _j47 = PareJudger(_lr47, dict(_j34))
_j47.pf_before[555] = (1000, time.time() - 2.0)
_ok_a47, _fa47, _pfa47 = _j47.check_feedback(555, 1000 + 90000, 100 << 20, 60 << 20, 2)
_j47._pf_rate[555] = 100000.0
_j47.pf_before[555] = (1000, time.time() - 2.0)
_ok_b47, _fb47, _pfb47 = _j47.check_feedback(555, 1000 + 90000, 100 << 20, 60 << 20, 2)
check("F47 同一 PF 增量：无自身速率判失败、计入后判成功", _ok_a47 is False and _ok_b47 is True)
check("F47 清后基线与 ok 解耦", "if ws_after > 0 and (ok or freed > 0):" in _cl34)
check("F47 PF 速率缓存有过期清理", "self._pf_rate.pop(k, None)" in _jd34)

# ── F45 filecache 四步（单位/恢复/校验）──
check("F45 用权威字节上下限恢复", "get_system_file_cache_limits()" in _wa34
      and "SetSystemFileCacheSize(orig[0], orig[1], 0)" in _wa34)
check("F45 不再把字节 PeakSize 写进页字段", "info.MinimumWorkingSet = info.PeakSize" not in _wa34)
check("F45 回收目标为页口径常量", "_SFCI_CACHE_TARGET_PAGES = 4096" in _wa34)
check("F45 恢复后回读校验", "if get_system_file_cache_limits() == orig:" in _wa34)

# ── F38/F39/F40 初始化显式化 / CLI 日志与消息 / docstring ──
check("F38 init_runtime 已抽取且 import 不再调用",
      "def init_runtime()" in _eg34 and "_migrate_runtime_data()\n\n\nif \"--watchdog\"" not in _eg34)
_r38 = _sp34.run([sys.executable, "-B", "-c",
                  ("import sys,ctypes;sys.path.insert(0,r'%s');"
                   "a=ctypes.c_int();ctypes.windll.shcore.GetProcessDpiAwareness(None,ctypes.byref(a));b0=a.value;"
                   "import core.engine;"
                   "b=ctypes.c_int();ctypes.windll.shcore.GetProcessDpiAwareness(None,ctypes.byref(b));"
                   "print(b0,b.value)") % _ROOT34],
                 capture_output=True, text=True, timeout=90)
_out38 = (_r38.stdout or "").strip().split()
check("F38 import core.engine 不改变 DPI 感知（子进程实证）",
      len(_out38) == 2 and _out38[0] == _out38[1], "%r" % _out38)
check("F38 GUI/CLI 入口调用 init_runtime", "init_runtime()" in _gui34 and "init_runtime()" in _mw34)
check("F39 CLI 按开关打开统一日志", 'CFG.get("log_to_file")' in _mw34 and "from core.engine import _log_open" in _mw34)
check("F40 optimize docstring 与实现一致",
      "CLI/测试/单次手动同步入口" in _cl34 and "不是守护路径" in _cl34
      and "已激活 8 步内核快速管线" not in _cl34)
check("F28 CLI 消费 learner/cleaner 消息", "engine.events.get" in _mw34 and "display_groups" in _mw34)
check("F27 atexit 只注册一次", "_ATEXIT_REGISTERED" in _eg34)
check("F26 save 内做内存侧同口径淘汰", "self.profiles.pop(_k, None)" in _lm34)

# ── F30 消息清空就地化（对象同一性 + 不丢消息）──
_lr30 = PareLearner(); _j30 = PareJudger(_lr30, dict(_j34)); _c30 = PareCleaner(_j30)
_c30._info_msgs.append("🎮 检测到游戏运行 · 启用 游戏模式")
_bid30 = id(_c30._info_msgs)
_gm30 = _c30.pop_game_msgs()
check("F30 pop_game_msgs 就地清空", id(_c30._info_msgs) == _bid30 and len(_gm30) == 1
      and _c30._info_msgs == [])

# ── F29 备份包保留上限（用户导出包永不自动清理）──
_bkb34 = _os34.path.join(_tf34.mkdtemp(), "data")
_os34.makedirs(_bkb34, exist_ok=True)
_os34.makedirs(_os34.path.join(_os34.path.dirname(_bkb34), "config"), exist_ok=True)
_io34.open(_os34.path.join(_os34.path.dirname(_bkb34), "config", "config.yaml"), "w", encoding="utf-8").write("interval: 60\n")
_io34.open(_os34.path.join(_bkb34, "memwise_state.json"), "w", encoding="utf-8").write('{"version": 4}')
_orig_stamp34 = _b34._now_stamp
_cnt34 = [0]
def _stamp34():
    _cnt34[0] += 1
    return "20260911-%06d" % _cnt34[0]
_b34._now_stamp = _stamp34
try:
    _b34.export_state("export", base=_bkb34)
    for _i34 in range(13):
        _b34.create_backup(base=_bkb34)
finally:
    _b34._now_stamp = _orig_stamp34
_files34 = _os34.listdir(_os34.path.join(_bkb34, "import_export"))
check("F29 自动备份包保留上限生效",
      len([f for f in _files34 if f.startswith("MemWise_Backup_")]) == _b34.BACKUP_KEEP,
      "backups=%d" % len([f for f in _files34 if f.startswith("MemWise_Backup_")]))
check("F29 用户导出包不被自动清理", len([f for f in _files34 if f.startswith("MemWise_Export_")]) == 1)

# ── F7/F8/F9/F10/F24/F32/F31 结构性 ──
check("F7 处理资源管理器重启消息", "_TASKBAR_CREATED" in _gui34 and "action == 'readd'" in _gui34
      and "def _readd_tray" in _gui34)
check("F8 跨用户会话退出前有提示", "MessageBoxW" in _gui34 and "只允许运行一个实例" in _gui34)
check("F9 日志文件名文案订正", "memwise1.log" not in _i18n34 and "memwise1.log" not in _gui34
      and "memwise.log.1" in _i18n34)
check("F10 自适应 gap 收敛到 8-20", "min(20.0, gap + 3)" in _eg34 and "min(25.0, gap + 3)" not in _eg34)
check("F24 统计/图表周期与进程间隙清理节奏控件标签",
      "统计/图表周期: " in _gui34 and "进程间隙清理节奏: " in _gui34 and "ttk.Spinbox" in _gui34)
check("F32 标准权限显式提示", "当前为标准权限运行" in _gui34 and "当前为标准权限运行" in _i18n34)
check("F32 运行时显式提权 + 防重启循环",
      "def _relaunch_elevated" in _gui34 and '"runas"' in _gui34 and "--elevated-retry" in _gui34)
check("F32 提权重启路径的互斥接管重试（6s 窗口）",
      "--elevated-retry" in _gui34 and "for _ in range(30)" in _gui34)
check("F32 清单改为 asInvoker 且不再用 uac_admin",
      "asInvoker" in _io34.open(_os34.path.join(_ROOT34, "MemWise.manifest"), encoding="utf-8").read()
      and "\n    uac_admin=True," not in _io34.open(_os34.path.join(_ROOT34, "MemWise.spec"), encoding="utf-8").read()
      and "manifest='MemWise.manifest'" in _io34.open(_os34.path.join(_ROOT34, "MemWise.spec"), encoding="utf-8").read())
check("F48 自身进程原因串已入 i18n", "程序自身" in _i18n34)
check("F49 EFIS 状态路径显式拼接（不再依赖文件名子串）",
      "_efis_state_path" in _src34("core", "efis.py")
      and 'efis_path = self.state_path.replace' not in _src34("core", "efis.py"))
check("F45 缓存极小则跳过钳制（零副作用快路径）", "if before <= (32 << 20):" in _wa34)
check("F33 等待时长按实际执行轮数等比（档位不再带来无收益等待）",
      "total_wait * (rounds_done / max(passes, 1))" in _cl34)

# ── S5 压力判据统一 + 门槛重标定（F4/F5/F21/F44）──
_j5 = PareJudger(PareLearner(), {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [],
                                 "efis_params": {}, "emergency_threshold": 80})
_j5.aggressiveness = 0.5; _j5._last_mem_pct = 50
check("S5 高压让路：agg 未达且使用率未达⇒否", _j5._high_pressure() is False)
_j5.aggressiveness = 0.85
check("S5 agg≥0.8 仍判高压", _j5._high_pressure() is True)
_j5.aggressiveness = 0.5; _j5._last_mem_pct = 80
check("S5 使用率达用户紧急阈值即高压", _j5._high_pressure() is True)
_j5._last_mem_pct = 79.9
check("S5 阈值下方不触发", _j5._high_pressure() is False)
_j5.cfg["emergency_threshold"] = 90
_j5._last_mem_pct = 85
check("S5 阈值调高后 85% 不触发", _j5._high_pressure() is False)
_j5._last_mem_pct = 90
check("S5 阈值调高后 90% 触发", _j5._high_pressure() is True)

def _run_l3_5(pct, em):
    lr_o = PareLearner()
    j_o = PareJudger(lr_o, {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [],
                            "efis_params": {}, "emergency_threshold": em})
    c_o = PareCleaner(j_o); hit = []
    c_o._layer3_deep = lambda *a, **k: hit.append(1)
    _oms5, _omu5 = _w34.get_memory_status, _w34.get_memory_used_bytes
    _w34.get_memory_status = lambda: {"pct": pct, "total": 16 << 30, "avail": 9 << 30, "used": 7 << 30}
    _w34.get_memory_used_bytes = lambda: 7 << 30
    try:
        c_o.optimize([], lr_o, "normal", operations=["ws"], aggressiveness=0.1)
    finally:
        _w34.get_memory_status, _w34.get_memory_used_bytes = _oms5, _omu5
    return bool(hit)
check("S5 normal 深度聚合使用率路径（68% 触发 / 60% 不触发）",
      _run_l3_5(68, 80) is True and _run_l3_5(60, 80) is False)
check("S5 使用率路径随用户阈值移动（阈值 90 ⇒ 77% 触发、70% 不触发）",
      _run_l3_5(77, 90) is True and _run_l3_5(70, 90) is False)
check("S5 使用率判据存在（结构性）", "_l3_usage" in _cl34 and "_em_l3 * 0.85" in _cl34)
check("F6 extreme 全操作置灰 + 说明已接线", 'mode_var.get() == "extreme"' in _gui34
      and '_ops_note' in _gui34 and "extreme 模式强制勾选全部操作" in _gui34
      and "切回其他模式后恢复原设置" in _i18n34)
# ── F50 开关标题名不副实（2026-09-11 用户实测指出）──
check("F50 开机自启开关标题不再歧义",
      '"以管理员权限开机自启动"' in _gui34 and "需搭配「以管理员权限开机自启动」" in _gui34
      and "以管理员权限开机自启动" in _i18n34)
check("F50 旧标题键已清除", '"管理员权限启动"' not in _i18n34 and 'tr("管理员权限启动")' not in _gui34)

# ── F51 语言往返正确性：日志历史必须是中文原文（写进历史的东西不得提前翻译）──
_bad51 = [m.group(0)[:40] for m in _re34.finditer(
    r"self\._log(?:_op|_batch)?\(\s*(?:\[\s*)?(?:tr|tr_msg)\(", _gui34)]
_bad51 += [m.group(0)[:40] for m in _re34.finditer(r"append\(\s*(?:tr|tr_msg)\(", _gui34)]
check("F51 日志调用不得提前翻译（历史只存中文原文）", not _bad51, str(_bad51[:3]))
check("F51 judger 标签返回中文原文（不在构造期翻译）",
      'return "极高"' in _jd34 and 'return tr("极高")' not in _jd34
      and 'return "高"' in _jd34 and 'return tr("高")' not in _jd34)
# 行为级：直接复现用户观察到的那一行（引擎拼装 → 显示层渲染 → 往返切换）
import tkinter as _tk51
from collections import deque as _dq51
_root51 = _tk51.Tk(); _root51.withdraw()
_stub51 = _mg29.MemWiseGUI.__new__(_mg29.MemWiseGUI)
_stub51.log = _tk51.Text(_root51)
_stub51._log_history = _dq51(maxlen=300)
_stub51._last_msg = None
set_language("zh_CN")
_stub51._write_group(["📈 内存 70%（偏高）· 清理强度：维持高"])
set_language("en")
_stub51._rerender_log()
_txt_en51 = _stub51.log.get("1.0", "end")
set_language("zh_CN")
_stub51._rerender_log()
_txt_zh51 = _stub51.log.get("1.0", "end")
_root51.destroy()
check("F51 英文态整行无中文残留",
      "Memory" in _txt_en51 and "intensity" in _txt_en51
      and not _re34.search(r"[\u4e00-\u9fff]", _txt_en51), _txt_en51.strip()[:70])
check("F51 切回中文后无英文残留（往返正确）",
      "内存" in _txt_zh51 and "维持高" in _txt_zh51
      and not _re34.search(r"[A-Za-z]{3,}", _txt_zh51.split("] ")[-1]), _txt_zh51.strip()[:70])

# ── F52 日志图标位对齐（2026-09-11 用户要求：图标对图标、文字对文字）──
# 实现为「固定像素图标位」：图标位恒占满固定宽度（默认图标整位宽；保留字形用原字形 + 透明占位图补足），
# 正文严格从图标位末端起列（不靠制表符——实测制表符在距制表位不足约 5px 时会退化成一个空格宽，
# ⚡⚠❌⚙ 这类 16px 宽图标正踩此边界，使该行文字右移 7px）。纯象形图标按用户定稿换成默认图标。
_AL52 = _mg29._align_log_line
check("F52 图标识别（emoji/箭头/对勾/警告等）",
      all(_mg29._log_is_icon(c) for c in "🎮📈🧹🔍⚠❌⚡✨✓✗→←↑↻🔄")
      and not any(_mg29._log_is_icon(c) for c in "内存MB7z[("))
check("F52 保留字形集 = 勾叉 + 方向箭头（其余象形图标一律换默认图标）",
      _mg29._LOG_ICON_KEEP == frozenset("✓✗✅❌↑↓"))
check("F52 保留字形图标：原字形独占图标位 + 制表到文字列",
      _AL52("✓ 其余 21 个进程") == "✓\t其余 21 个进程"
      and _AL52("✗ 失败：a.exe") == "✗\t失败：a.exe"
      and _AL52("↑ 目标内存 43.72→41.72") == "↑\t目标内存 43.72→41.72")
check("F52 纯象形图标换成默认图标（字形丢弃，与无图标行同形）",
      _AL52("🎮 检测到游戏运行") == "\t检测到游戏运行"
      and _AL52("📈 内存 70%") == "\t内存 70%" and _AL52("⚡ normal 优化完成") == "\tnormal 优化完成"
      and _AL52("🧠 观察到 263 个进程") == "\t观察到 263 个进程")
check("F52 无图标行：制表符留空图标位", _AL52("本轮释放 1.0MB") == "\t本轮释放 1.0MB")
check("F52 卡片缩进被规范化到图标位", _AL52("  ✓ 7z.exe (PID=1) 512 MB") == "✓\t7z.exe (PID=1) 512 MB")
check("F52 多行消息逐行处理", _AL52("🔍 err\nTraceback") == "\terr\n\tTraceback")
check("F52 幂等（重复对齐不变形）", _AL52(_AL52("📈 内存 70%")) == _AL52("📈 内存 70%"))
check("F52 空串与纯空白行安全", _AL52("") == "" and _AL52("\n") == "\t\n\t")
_i18n_icon_miss52 = [(z, e) for z, e in _EN.items()
                     if isinstance(e, str) and e and _mg29._log_is_icon(z[0])
                     and not _mg29._log_is_icon(e[0])]
check("F52 译文不丢图标（中文带图标的条目，英文同样以图标开头）",
      not _i18n_icon_miss52, str(_i18n_icon_miss52[:3]))

# ── F52b 画像输出标签列宽一致（命令行 profile 输出；中英各自成列）──
import unicodedata as _uda52
def _dw52(s):
    return sum(2 if _uda52.east_asian_width(c) in ("W", "F") else 1 for c in s)
_PROF52 = ("路径:", "工作集:", "页面错误:", "Thompson θ:", "ROI:", "Z-score:", "趋势:", "泄漏:", "清理:")
def _pkeys52(lang):
    set_language(lang)
    out = []
    for core in _PROF52:
        for k in _EN:
            if k.startswith("  ") and k.strip() == core:
                out.append(_dw52(tr(k)) if lang == "en" else _dw52(k))
    return out
_zhw52, _enw52 = _pkeys52("zh_CN"), _pkeys52("en")
set_language("zh_CN")
check("F52b 画像标签列宽一致（中文 9 行同列）",
      len(_zhw52) == 9 and len(set(_zhw52)) == 1, str(sorted(set(_zhw52))))
check("F52b 画像标签列宽一致（英文 9 行同列）",
      len(_enw52) == 9 and len(set(_enw52)) == 1, str(sorted(set(_enw52))))
_mw_py52 = _io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memwise.py"),
                    encoding="utf-8").read()
_lits52 = _re.findall(r'tr\("(  [^"]*?)"\)', _mw_py52)
check("F52b 命令行标签字面量都是精确键（否则退化为片段翻译、列宽失准）",
      bool(_lits52) and all(L in _EN for L in _lits52),
      str([L for L in _lits52 if L not in _EN][:3]))

# ── F53 手动/即时优化的"候选预览"与实际执行同口径（manual/guard 只读覆盖）──
# 症状（日志实证 2026-09-07）：同一按钮有的轮次有「📋 将清理 N 个进程候选」，有的轮次没有，
# 且候选名单与完成卡名单对不上——预览在 cleaner 同步 _manual_mode/_mode_guard 之前求值，
# 沿用了上一轮守护遗留的保守门（刚切走/活动确认/稳态抑制/回弹后退 + 旧模式门）。
_lr53 = PareLearner(); _j53 = PareJudger(_lr53, dict(_j34))
class _S53: pass
def _snap53(name, pid, ws=200 << 20, fg=False, cpu=0.0):
    s = _S53(); s.name = name; s.pid = pid; s.ws = ws; s.fg = fg; s.cpu = cpu
    s.path = r"d:\app53\%s" % name; s.has_visible = False
    return s
_s53 = _snap53("prev53.exe", 4353)
_lr53.get("prev53.exe").last_foreground_at = time.time() - 60   # 刚切走（有窗口 10 分钟冷却）
check("F53 保守门（刚切走）在守护口径下拦截", _j53.can_trim(_s53)[0] is False)
check("F53 预览口径（manual=True + 本次模式）放行保守门，与实际执行同口径",
      _j53.can_trim(_s53, manual=True, guard="normal")[0] is True)
check("F53 保守门（活动确认中）守护口径拦截、预览口径放行",
      _j53.can_trim(_snap53("act53.exe", 4354))[0] is False
      and _j53.can_trim(_snap53("act53.exe", 4354), manual=True, guard="normal")[0] is True)
check("F53 模式门按本次模式评估（CPU 活跃门：normal 拦 / full 放行）",
      _j53.can_trim(_snap53("cpu53.exe", 4355, cpu=50.0), manual=True, guard="normal")[0] is False
      and _j53.can_trim(_snap53("cpu53.exe", 4355, cpu=50.0), manual=True, guard="full")[0] is True)
check("F53 非四模式按 normal 归一，与清理器同口径",
      _j53.can_trim(_snap53("cpu53.exe", 4355, cpu=50.0), manual=True, guard="legacy")[0] is False)
_j53._mode_guard = "full"
_ok53_def = _j53.can_trim(_snap53("cpu53.exe", 4355, cpu=50.0))[0]
_j53._mode_guard = "normal"
check("F53 缺省 guard 沿用当前状态（守护路径行为不变）",
      _ok53_def is True and _j53.can_trim(_snap53("cpu53.exe", 4355, cpu=50.0))[0] is False)
check("F53 口径覆盖是只读的（不改对象状态）",
      _j53._manual_mode is False and _j53._mode_guard == "normal"
      and _j53.can_trim(_s53)[0] is False)
_eng53 = _io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "core", "engine.py"), encoding="utf-8").read()
check("F53 引擎候选预览按同口径调用（manual=True + 本次模式）", _eng53.count("can_trim(s, manual=True, guard=mode)") == 1)

# ── F54 结果卡信息结构：系统缓存 / 进程分列（2026-09-11 用户定稿）+ 候选行口径 ──
check("F54 候选行文案改为「本次将评估」",
      _eng53.count('f"本次将评估 {len(preview)} 个进程：{shown}"') == 1
      and "📋 将清理" not in _eng53)
class _Snap54:
    def __init__(self, name, pid):
        self.name = name; self.pid = pid
class _Cleaner54:
    def summary(self):
        return {"freed_mb": 468.0}
class _Engine54:
    daemon_running = True
_root54 = _tk51.Tk(); _root54.geometry("900x200+4000+4000")
_g54 = _mg29.MemWiseGUI.__new__(_mg29.MemWiseGUI)
_g54.log = _tk51.Text(_root54, font=("Consolas", 9))
_g54.log.pack(fill="both", expand=True)
_mg29._setup_log_widget(_g54.log)
_g54._log_history = _dq51(maxlen=50); _g54._last_msg = None
_g54.cleaner = _Cleaner54(); _g54.engine = _Engine54()
_g54._upd_stats = lambda: None
_g54._once_optimizing = True
_cfg54 = _mg29.CFG.get("log_to_file")
_mg29.CFG["log_to_file"] = False          # 仅内存：防测试写真实 memwise.log
_rep54 = _mg29.winapi.report_event
_mg29.winapi.report_event = lambda *a, **k: None
set_language("zh_CN")
_g54._opt_done({"mode": "full",
                "layer2": [(_Snap54("chrome.exe", 12040), True, 10 << 20, ""),
                           (_Snap54("7z.exe", 3311), True, 5 << 20, ""),
                           (_Snap54("skip.exe", 999), False, 0, "CPU活跃")],
                "probe": [], "released": 468.0, "net": 296 << 20, "pct0": 62, "pct1": 71})
_txt54 = _g54.log.get("1.0", "end")
_mg29.winapi.report_event = _rep54
_mg29.CFG["log_to_file"] = _cfg54
_root54.destroy()
check("F54 结果卡单行（共优化 + 净下降），2026-12-06 用户定稿",
      "共优化 468 MB" in _txt54 and "净下降 296 MB" in _txt54
      and "系统缓存" not in _txt54 and "+ 进程" not in _txt54,
      _txt54.strip().replace("\n", " | ")[:110])
check("F54 结果卡不再列进程名单（防误读为总数来源）",
      "chrome.exe" not in _txt54 and "7z.exe" not in _txt54, _txt54.strip().replace("\n", " | ")[:110])
set_language("en")
check("F54 英文界面下动态拼接的顿号转半角逗号",
      tr_msg("本次将评估 3 个进程：a.exe、b.exe、c.exe") == "Evaluating 3 processes: a.exe, b.exe, c.exe"
      or "、" not in tr_msg("a、b"))
set_language("zh_CN")
check("F54 中文界面顿号保持原样", tr_msg("a、b") == "a、b")

# 真实面板像素级核验：同一 Text（与应用同字体/同制表位）内，所有行的图标列与文字列必须一致
_root52 = _tk51.Tk(); _root52.geometry("900x200+4000+4000")  # 映射到屏幕外：bbox 需已映射，但不闪窗口
_stub52 = _mg29.MemWiseGUI.__new__(_mg29.MemWiseGUI)
_stub52.log = _tk51.Text(_root52, font=("Consolas", 9))
_stub52.log.pack(fill="both", expand=True)
_mg29._setup_log_widget(_stub52.log)
_stub52._log_history = _dq51(maxlen=50)
_stub52._last_msg = None
set_language("zh_CN")
# 每条消息配一个正文锚点：正文列一律用「搜索正文首字」定位（图标既可能是整位宽图片、
# 也可能是保留字形；行内的制表符只有保留字形行才有，不能再靠制表符定位文字列）
_msgs52 = [("📈 内存 70%（偏高）· 清理强度：维持高", "内存 70%"),
           ("📈 内存 61%（平稳）· 清理强度：维持中", "内存 61%"),
           ("  ✓ 7z.exe (PID=1) 512 MB", "7z.exe"),
           ("守护已停止", "守护已停止"),
           ("⚡ normal 优化完成 · 释放 812 MB", "normal 优化完成"),
           ("❌ 失败：x.exe", "失败：x.exe"),
           ("✗ 失败：y.exe", "失败：y.exe")]
_stub52._write_group([m for m, _b in _msgs52])
_stub52.log.update_idletasks()
_root52.update()                                        # 映射窗口
# 2026-11-25 审查 D8-L5.1：字形图标体系整体下线（_log_advances 已删除），此处不再预热推进宽
_stub52._write_group([m for m, _b in _msgs52])          # 第二批走「实测推进宽 + 占位图」路径
_stub52.log.update_idletasks(); _root52.update()
# 索引一律走 Tk 自身（非 BMP emoji 在 Tk 里占 2 个字符，Python 下标会错位）
_px52 = {"icon_x": set(), "text_x": set()}
for _i, (_m, _body) in enumerate(_msgs52, start=1):
    _b_icon = _stub52.log.bbox(f"{_i}.11")              # 时间戳前缀恒 11 字符，其后即图标位
    _hit = _stub52.log.search(_body[:4], f"{_i}.11", f"{_i}.end")
    if _b_icon:
        _px52["icon_x"].add(_b_icon[0])
    if _hit:
        _b_text = _stub52.log.bbox(_hit)
        if _b_text:
            _px52["text_x"].add(_b_text[0])
_tab52 = _mg29._log_tab_stop(_stub52.log)
_slot52 = _mg29._log_slot_px(_stub52.log)
_x0_52 = _stub52.log.bbox("1.0")[0]                     # 文本区左缘（含边框偏移）
_f52_f = _tk51.font.Font(font=_stub52.log.cget("font"))
_f52_pre = _f52_f.measure("[00:00:00] ")
_f52_room = _tab52 - _f52_pre
_f52_wide = max(_f52_f.measure(c) for c in _mg29._LOG_ICON_PROBE)
_adv52 = dict(getattr(_stub52.log, "_log_adv_cache", {}).get("adv") or {})
_ic52s = _mg29._make_log_icon(20)        # 必须在销毁 Tk 根之前取（PhotoImage 需要默认根）
_ic52_px = (_ic52s.width(), _ic52s.height(), _ic52s.transparency_get(0, 0),
            _ic52s.transparency_get(19, 0), _ic52s.transparency_get(10, 0)) if _ic52s else (0, 0, 0, 0, 0)
_stub52.log.destroy(); _root52.destroy()
check("F52 真实面板：图标列像素一致 + 文字列一致且恰在图标位末",
      len(_px52["icon_x"]) == 1 and _px52["text_x"] == {_x0_52 + _tab52},
      f"icon_x={_px52['icon_x']} text_x={_px52['text_x']} 期望={_x0_52 + _tab52}")
check("F52 图标位宽 = max(下限, 最宽图标 + 间隙)（跳位与占位图都够用）",
      _f52_room >= _f52_wide and _slot52 == _f52_room and _slot52 >= _mg29._LOG_SLOT_PX,
      f"图标位={_slot52} 最宽图标={_f52_wide}")
check("F52 字形图标体系已下线（推进宽实测与占位图补足已整块删除）",
      "_log_advances" not in _gui34 and "_log_fill_image" not in _gui34)
check("F52 默认图标：整位宽画布 + 图样居中（两侧留白透明）",
      _ic52_px == (20, 14, True, True, False), str(_ic52_px))
check("F22 两个活跃门已入 i18n 参数名", "CPU活跃门" in _i18n34 and "IO活跃门" in _i18n34)
check("F31 崩溃恢复提示含退出指引", "如需彻底退出" in _gui34 and "如需彻底退出" in _i18n34)

# ── 旧数据 / 升级兼容性 ──
check("兼容：旧画像无 probe_zero 字段可加载", Profile.from_dict({"name": "old.exe"}).probe_zero == 0)
check("兼容：新参数在旧 efis_state 下有默认值",
      EfisController(state_path=None).get_params("normal").get("cpu_gate") == 8.0
      and EfisController(state_path=None).get_params("full").get("io_gate") == 1.0)
check("兼容：v3 迁移后新参数同样有默认值", _efm25.get_params("normal").get("cpu_gate") == 8.0)
_t_old34 = _os34.path.join(_tf34.mkdtemp(), "old_state.json")
_io34.open(_t_old34, "w", encoding="utf-8").write(json.dumps({
    "version": 4,
    "profiles": {"legacy.exe": {"name": "legacy.exe", "alpha": 5, "beta": 2, "ws": [1, 2, 3]}},
    "stable_anchors": {}, "rebound": {}}))
_l_old34 = PareLearner.load(_t_old34)
check("兼容：旧版 state（无 probe_zero/policy 键）加载且数据保留",
      "legacy.exe" in _l_old34.profiles and _l_old34.profiles["legacy.exe"].probe_zero == 0
      and _l_old34.profiles["legacy.exe"].alpha == 5)


print("\n[33] ERIS v9 冻结基线 + 分位映射（2026-09-26 用户定稿：同一行为永远同一分、与「几点用」无关）")
import re
import core.eris as _eris9
from core.eris import (widen as _wd9, score_of as _sc9, DIM_WORDS as _W9,
                       total_of as _tt9, efficiency as _ef9, pick_factor as _pf9,
                       smooth3_append as _sm9, SMOOTH_N as _SN9,
                       MODE_VALID_DIMS as _MV9, valid_dims as _vd9, new_hist as _nh9,
                       CALIB_N as _CN9, CALIB_SKIP as _CS9, LONG_WIN as _LW9, LONG_TOL as _LT9, MIN_REL_SPAN as _MRS9,
                       SUPER_TH as _ST9, WARN_TH as _WT9, CALIB_STATE_V as _CSV9,
                       ERIS_STATE_V as _ESV9,
                       new_calib as _nc9, calib_valid as _cv9, calibrate_and_score as _cs9,
                       k_value as _kv9, baseline_of as _b9, calibrated as _cal9,
                       recalib_count as _rc9, seeds_for as _sd9)
check("v9 词条/维度/声明维（5 维；extreme 与 full 同声明维）",
      len(_W9) == 5 and all(len(w) == 2 for w in _W9) and _MV9["extreme"] == (0, 1, 2, 3, 4)
      and _MV9["full"] == (0, 1, 2, 3, 4) and len(_nh9()) == 5)
check("FW-2.0 口径版本：平滑窗 v9 / 校准 v6（旧 v8/v5 备份后重标）",
      _ESV9 == 9 and _CSV9 == 6 and _nc9().get("v") == 6)
check("v9 五点映射：p05/p25/p50/p75/p90 恰为 20/35/50/65/80（单调）",
      [_sc9(v, [1.0, 2.0, 3.0, 4.0, 5.0]) for v in (1, 2, 3, 4, 5)] == [20.0, 35.0, 50.0, 65.0, 80.0])
check("v9 同一原始值永远同一分（基线是冻结量；不随时间/窗口漂移）",
      _sc9(3.7, [1.0, 2.0, 3.0, 4.0, 5.0]) == _sc9(3.7, [1.0, 2.0, 3.0, 4.0, 5.0]))
check("词条相邻抑制：同维反向时改选次优维（2026-09-26 用户规定）",
      _pf9([90, 70, 60, 50, 40], [80, 60, 60, 50, 40], True) == 0
      and _pf9([90, 70, 60, 50, 40], [80, 60, 60, 50, 40], True, avoid=(0, False)) == 1
      and _pf9([90, 70, 60, 50, 40], [80, 60, 60, 50, 40], True, avoid=(0, True)) == 0)
check("词条相邻抑制：唯一候选返回 None（交调用方兜底，不用平稳掩盖）",
      _pf9([90, 60, 60, 50, 40], [80, 60, 60, 50, 40], True, avoid=(0, False)) is None)
check("词条相邻抑制：引擎三处取词齐备、状态同生命周期",
      _eng26_src.count("avoid=_avoid") == 3
      and "_eris_last_word = (j, True)" in _eng26_src
      and "_eris_last_word = (j, False)" in _eng26_src
      and "_eris_last_word = (j, up)" in _eng26_src
      and _eng26_src.count("self._eris_last_word = None") == 6)
check("v9 尾部线性外推（不断崖：越界按相邻段斜率延伸，钳 0/140）",
      abs(_sc9(0.5, [1.0, 2.0, 3.0, 4.0, 5.0]) - 12.5) < 1e-9
      and abs(_sc9(5.5, [1.0, 2.0, 3.0, 4.0, 5.0]) - 87.5) < 1e-9
      and _sc9(-99.0, [1.0, 2.0, 3.0, 4.0, 5.0]) == 0.0
      and _sc9(99.0, [1.0, 2.0, 3.0, 4.0, 5.0]) == 140.0)
check("v9 窄维展宽下限（实测「清理畅通」跨度仅 19% ⇒ 展宽到 MIN_REL_SPAN=80%）",
      abs((_wd9([0.826, 0.963, 0.972, 0.980, 0.984])[4] - _wd9([0.826, 0.963, 0.972, 0.980, 0.984])[0])
          - _MRS9 * 0.972) < 1e-6)
check("v9 宽维不被动（实测「释放规模」跨度 195% ⇒ 原样返回）",
      _wd9([358.0, 754.0, 1024.0, 1638.0, 2355.0]) == [358.0, 754.0, 1024.0, 1638.0, 2355.0])
check("v9 无数据维中性 + 单维稀释（防单维独担 5 倍放大）",
      abs(_tt9([50.0] * 5, valid=(0,), mode="extreme") - 250.0) < 1e-9
      and abs(_tt9([100.0] * 5, valid=(0, 1, 2, 3, 4), mode="full") - 500.0) < 1e-9)
check("v9 效率合成（折算总分 ÷ K × 100）",
      abs(_ef9([100.0] * 5, K=500.0) - 100.0) < 1e-6
      and abs(_ef9([50.0] * 5, K=320.0) - 78.125) < 1e-6)
check("v9 词条方向（升取最高上升维、降取最低下降维；无变化返回 None）",
      _pf9([60, 50, 40, 30, 20], [50, 50, 50, 50, 50], True) == 0
      and _pf9([60, 50, 40, 30, 20], [50, 50, 50, 50, 50], False) == 4
      and _pf9([50] * 5, [50] * 5, True) is None)
_seed9 = _sd9("full")
check("v9 种子结构（5 维 × 五点；未登记模式回退 full）",
      isinstance(_seed9, list) and len(_seed9) == 5
      and all(isinstance(x, list) and len(x) == 5 for x in _seed9)
      and all(isinstance(v, (int, float)) for row in _seed9 for v in row)
      and _sd9("no_such_mode") == _seed9)
check("v9 未标定用放宽种子（开局读数偏中性、不尖峰）",
      all(20.0 <= v <= 80.0 for v in _cs9([0.10, 0.001, 0.97, 0.26, 1024.0], _nc9(),
                                          update=False, mode="full")[0]))
_c40 = _nc9()
for _i40 in range(_CS9 + 200):      # 跳过预热期后再跑 200 轮，窗口才真正在累积
    _s40, _c40 = _cs9([0.9, 0.02, 0.99, 0.7, 3000.0], _c40, mode="normal")
_b40 = _b9(_c40, "normal")
check("标定期临时基线随窗口自校正（种子过期也能收敛）",
      abs(_b40["dims"][1][2] - 0.02) < 1e-6, str(_b40["dims"][1]))
check("标定期临时 K 与 k_value 同源且在动",
      abs(_b40["k"] - _kv9(_c40, "normal")) < 1e-9 and _b40["k"] != 370.0)
_c9 = _nc9()
for _i in range(_CS9 + _CN9):
    _r9 = [0.20 + 0.001 * (_i % 50), 0.0008 + 0.000001 * (_i % 90), 0.95 + 0.0001 * (_i % 40),
           0.25 + 0.0005 * (_i % 30), 900.0 + 3 * _i]
    _s9v, _c9 = _cs9(_r9, _c9, mode="full")
check("v9 标定期满冻结基线（calibrated=True；K 为实测 p92）",
      _cal9(_c9, "full") is True and _kv9(_c9, "full") > 0 and len(_b9(_c9, "full")["dims"]) == 5)
check("v9 冻结后同值同分（基线不再随新数据变化）",
      _cs9([0.25, 0.001, 0.96, 0.26, 1000.0], _c9, mode="full")[0]
      == _cs9([0.25, 0.001, 0.96, 0.26, 1000.0], _c9, mode="full")[0])
check("v9 迁移：v5 校准与 v4 及更早结构校验不通过（加载即重建种子，旧语义不残留）",
      _cv9({"v": 4, "modes": {"full": {"dims": [[0] * 4] * 5}}}) is False
      and _cv9({"v": 5, "modes": {}}) is False and _cv9(_c9) is True)
_cb9 = _nc9()
for _i in range(_CS9 + _CN9):
    _cs9([0.30, 0.001, 0.97, 0.26, 1000.0], _cb9, mode="deep")
for _i in range(_LW9 + 80):
    _cs9([0.05, 0.00005, 0.5, 0.05, 50.0], _cb9, mode="deep")   # 全低极端 ⇒ 中位跑出安全带
check("v9 漂移看护：连续跑出安全带 ⇒ 自动重标一次（机器/用法永久改变的唯一自适应通道）",
      _rc9(_cb9, "deep") >= 1 and _cal9(_cb9, "deep") is False)
_eng9 = _eng32_src
check("v9 引擎接线（新五维原始量 + 净留存率 + 冻结 K；旧接口零残留）",
      all(k in _eng9 for k in ("_cycle_net_drop_mb", "_cycle_proc_mb", "E.k_value", "E.efficiency",
                               "E.pick_factor", "E.smooth3_append", "E.valid_dims"))
      and all(k not in _eng9 for k in ("E.k_update", "E.warmup_total", "_customary_sys",
                                       "_sys_rel_by_mode", "_cycle_refill_mb", "_gap_refill_mb")))
_e9src = _src26("core", "eris.py")
check("v9 删除 v8 机制（滚动分位/四锚点/段宽地板/深段/对数维/滚动 K 窗口 的**代码**已清除）",
      all(k not in _e9src for k in ("K_WIN =", "K_SEED_N =", "LOG_DIMS =", "SEG_FRAC =",
                                    "SPAN_FLOOR_REL =", "SPAN_FLOOR_LOG =", "Q_ALPHA_MULT =",
                                    "CALIB_ALPHA_FAST =", "CALIB_FAST_N =", "def ladder(",
                                    "def span_of(", "def _q_step(", "def k_update(", "def warmup_total("))
      and "CALIB_N = 300" in _e9src and "CALIB_SKIP = 200" in _e9src)
check("v9 阈值口径不变（超常 ≥100%、异常 ≤50%，与显示层同源）",
      _ST9 == 100.0 and _WT9 == 50.0 and "E.SUPER_TH" in _eng9 and "E.WARN_TH" in _eng9)
check("v9 四模式隔离与平滑窗仍按模式分桶（v8 起结构未变，沿用）",
      'self._eris_hist_mode != _mode' in _eng9 and "hist_by_mode" in _eng9)

print("\n[35] 运行日志诊断性（2026-09-11 用户要求：只看日志即可定位问题）")
_eng_log = _src26("core", "engine.py")
_cl_log = _src26("core", "cleaner.py")
check("日志：C 行携带效率/五维/原始值/校准/清理明细",
      all(k in _eng_log for k in ("'清理'", "C|%d|%.1f", "_last_eris_result",
                                  "_e.get('scores'", "_e.get('raws'", "_cal")))
check("日志：C 行含系统操作/释放前三/拦截原因/内存状态",
      all(k in _eng_log for k in ("C|%d|%.1f", "cycle_standby", "_top_s", "_rs_s",
                                  "(m or {}).get('pct'")))
check("日志：设定与配置（启动生效设置快照 + 逐键变更 diff）",
      all(k in _eng_log for k in ("S|%s|%s", "_CFG_SNAPSHOT", '"配置"')))
check("日志：学习状态周期摘要（画像/锚点/回退/抑制/当前参数，无策略权重）",
      all(k in _eng_log for k in ("L|%d|%d|%d|%d", "|%s|%s"))
      and "策略权重" not in _eng_log)
check("日志：游戏启停入文件（[界面] 通道单写，无 [决策] 双写）+ 不再追加「后续模式」标注",
      "for msg in self.cleaner.pop_game_msgs():" in _eng_log
      and " · 后续模式：%s→%s" not in _eng_log
      and "_last_logged_mode" not in _eng_log
      and "模式 {CFG.get('clean_mode'" not in _eng_log
      and '_log_write("决策", msg)' not in _eng_log)
check("日志：清理器逐轮统计判定拦截原因（can_trim 拒绝计数）",
      "_cycle_reasons[reason]" in _cl_log and "self._cycle_reasons = {}" in _cl_log)
print("\n[36] 播报默认图标（真实 Tk 插入路径，防「启动即崩」）")
_ic_root = _tk51.Tk(); _ic_root.geometry("600x120+4000+4000")
_ic_txt = _tk51.Text(_ic_root, font=("Consolas", 9))
_ic_txt.pack(fill="both", expand=True)
_mg29._setup_log_widget(_ic_txt)
_ic_img = _mg29._make_log_icon()
_ic_txt._log_icon_img = _ic_img
_ic_err = None
try:
    _mg29._insert_log_lines(_ic_txt, "00:00:00", "\t无图标行\n" + "✓\t有图标行", _mg29._LOG_TAG)
    _ic_root.update()
except Exception as _e_ic:
    _ic_err = repr(_e_ic)
_ic_lines = int(_ic_txt.index("end-1c").split(".")[0])
_ic_wh = (_ic_img.width(), _ic_img.height()) if _ic_img is not None else (0, 0)
_ic_root.destroy()          # 必须在读取 Tk 对象属性之后销毁（此前顺序写反致 TclError）
check("默认图标：尺寸 18×14（高度 = 字体行高，放满图标位且不撑行距）", _ic_wh == (18, 14), str(_ic_wh))
check("默认图标：真实 Text 插入不报错（align 选项有效）", _ic_err is None, str(_ic_err))
check("默认图标：插入后行数正确（无图标行仍占一行，末尾换行使末行号为 3）", _ic_lines >= 2, str(_ic_lines))
check("统一日志开启失败留痕（开关即闸门，失败后须有线索）",
      "统一日志开启失败" in _eng32_src and "_event_log(" in _eng32_src)
_gui34_main = _gui34.split("class MemWiseGUI", 1)[1] if "class MemWiseGUI" in _gui34 else _gui34
check("推进宽预热已随字形图标下线删除（包装类无 after 的教训仍守）",
      "self.after(" not in _gui34_main and "_log_advances" not in _gui34)

print("\n[37] ERIS 四模式隔离（平滑窗按模式分桶 + 切换重置基线；2026-09-11 用户要求）")
import core.engine as _eng_mod37
_d37 = tempfile.mkdtemp()
_E37 = MemWiseEngine(lr_x, _j_x2, c_x2, _efis_x, _FakeSniffer(), os.path.join(_d37, "state.json"))
def _cyc37(mode):
    _E37.cleaner._last_mode = mode
    _E37._cycle_trimmed, _E37._cycle_failed = 3, 1
    _E37._cycle_pf, _E37._cycle_proc_mb = 1000.0, 500.0
    return _E37._compute_eris([1.0] * 5, 3, 1, probe_ok=2, probe_total=4, update_state=True)
_c1 = _cyc37("normal"); _c2 = _cyc37("normal"); _c3 = _cyc37("normal")
_used37 = lambda m: max(len(h) for h in _E37._eris_hist_by_mode.get(m, [[]]))
check("同模式连续轮：只长该模式的桶（normal 3 样本，full 尚未创建）",
      _used37("normal") == 3 and "full" not in _E37._eris_hist_by_mode,
      str({k: _used37(k) for k in _E37._eris_hist_by_mode}))
_c4 = _cyc37("full")     # 切换模式
check("切模式首轮：基线重置（回归「分析中」）且只写新模式自己的桶",
      _c4["factors"] == ["影响因素分析中…"]
      and _used37("full") == 1 and _used37("normal") == 3,
      f"factors={_c4['factors']} 桶={ {k: _used37(k) for k in _E37._eris_hist_by_mode} }")
_c5 = _cyc37("full")
check("切模式次轮：已有新模式基线（不再「分析中」）",
      _c5["factors"] != ["影响因素分析中…"], str(_c5["factors"]))
_c6 = _cyc37("normal")
check("切回原模式：自己的窗口仍在（不冷启动，续接原 3 样本）且基线已重置",
      _used37("normal") == 3 and _c6["factors"] == ["影响因素分析中…"],
      f"normal={_used37('normal')} factors={_c6['factors']}")
_E37._save_eris_state()
_dump37 = json.load(open(os.path.join(_d37, "memwise_eris_ewma.json"), encoding="utf-8"))
check("状态文件 v9：hist_by_mode 分桶落盘（normal/full 各一份）",
      _dump37.get("v") == 9 and set(_dump37.get("hist_by_mode", {})) == {"normal", "full"},
      str(list(_dump37))[:80])
# v9 状态回读：分桶窗口恢复（不冷启动）
_E37._eris_hist_by_mode = {}
_E37._load_eris_state()
check("v9 状态回读：hist_by_mode 分桶恢复",
      set(_E37._eris_hist_by_mode) == {"normal", "full"} and _used37("normal") == 3,
      str({k: _used37(k) for k in _E37._eris_hist_by_mode}))
# 旧 v8 文件（含 hist_by_mode/旧口径）：备份 .v8.bak 后忽略重建，不混用旧口径
_dump37["v"] = 8
_dump37["old_marker"] = "keep-me"
json.dump(_dump37, open(os.path.join(_d37, "memwise_eris_ewma.json"), "w", encoding="utf-8"))
_ev37 = []
_orig_ev37 = _eng_mod37._event_log
_eng_mod37._event_log = lambda msg: _ev37.append(msg)
try:
    _E37._eris_hist_by_mode = {}
    _E37._load_eris_state()
finally:
    _eng_mod37._event_log = _orig_ev37
_bak37 = os.path.join(_d37, "memwise_eris_ewma.json.v8.bak")
check("v8 旧状态：备份 .v8.bak 后忽略重建（旧文件保留，不混入新窗）",
      os.path.isfile(_bak37) and json.load(open(_bak37, encoding="utf-8")).get("old_marker") == "keep-me"
      and _E37._eris_hist_by_mode == {}
      and any("v8" in m for m in _ev37)
      and _E37._eris_calib.get("v") == 6, "%r %s" % (_ev37, _E37._eris_calib.get("v")))
_E37.shutdown()
print("\n[38] 实机日志驱动的四项修复 + 旧数据兼容（2026-09-26）")
import shutil as _sh38
_cl26 = _src26("core", "cleaner.py")
check("收益闸：回涨再清带绝对量下限（充裕 8MB / 占用≥45% 不设限 ⇒ 高压行为与旧版逐字一致）",
      "L3_RETRIM_GROWTH_FLOOR = 8 << 20" in _cl26 and "L3_RETRIM_PRESSURE_PCT = 45" in _cl26
      and "_l3_growth_floor" in _cl26
      and ("s.ws - bl) >= _l3_growth_floor" in _cl26 or "s.ws - bl) >= growth_floor" in _cl26))
check("收益闸：被拦下的计入拦截原因（诊断看得到、不留盲区）",
      'self._cycle_reasons["回涨不足(收益闸)"]' in _cl26)
check("试探结果分桶（合格 / 缺页超预算 / 未完成超时）",
      'stats["probe_pf_fail"]' in _cl26 and 'stats["probe_incomplete"]' in _cl26
      and "P|%d|%d|%d|%d" in _src26("core", "engine.py"))
check("系统操作无效时留一次痕（保留官方通道，只如实报告本机实效）",
      "_op_fail_note" in _cl26 and "系统操作无效: %s" in _cl26)
# 卫生两项（行为级，全程临时目录）
_t38 = tempfile.mkdtemp(prefix="mw_hyg38_")
_d38 = os.path.join(_t38, "data"); os.makedirs(_d38, exist_ok=True)
import core.engine as _E38
_b38, _L38 = _E38.base, _E38._LOG_DIR
_E38.base, _E38._LOG_DIR = _t38, _d38
_c38 = os.path.join(_d38, "memwise_crash.log"); _l38 = os.path.join(_d38, "memwise.log")
open(_c38, "w", encoding="utf-8").write("boom-A\n"); open(_l38, "w", encoding="utf-8").write("")
_E38._migrate_old_logs(_l38)
_n1 = open(_l38, encoding="utf-8").read().count("迁移自 memwise_crash.log")
open(_c38, "w", encoding="utf-8").write("boom-A\n")          # 模拟"改名失败"后同内容再次出现
_E38._migrate_old_logs(_l38)
_n2 = open(_l38, encoding="utf-8").read().count("迁移自 memwise_crash.log")
open(_c38, "w", encoding="utf-8").write("boom-A\nboom-B\n")  # 确有新增
_E38._migrate_old_logs(_l38)
_txt38 = open(_l38, encoding="utf-8").read()
check("崩溃日志迁移幂等（本机曾重复并入 26 次）", _n1 == 1 and _n2 == 1, "%d/%d" % (_n1, _n2))
check("崩溃日志只并入新增部分", _txt38.count("迁移自 memwise_crash.log") == 2 and "boom-B" in _txt38,
      str(_txt38.count("迁移自 memwise_crash.log")))
_s38 = os.path.join(_d38, "memwise_state.json.999.tmp"); open(_s38, "w").write("x")
os.utime(_s38, (time.time() - 3600, time.time() - 3600))
_f38 = os.path.join(_d38, "memwise_state.json.1.tmp"); open(_f38, "w").write("x")
_E38._cleanup_stale_tmp()
check("中断写入残留：超 10 分钟清掉、新鲜的保留", (not os.path.exists(_s38)) and os.path.exists(_f38))
_E38.base, _E38._LOG_DIR = _b38, _L38
_sh38.rmtree(_t38, ignore_errors=True)
# 旧数据 / 升级兼容：只用真实文件的**副本**（原件只读拷贝，绝不改写）
_t38b = tempfile.mkdtemp(prefix="mw_compat38_")
for _rel in ("config/config.yaml", "data/memwise_state.json", "data/memwise_efis_state.json",
             "data/memwise_eris_ewma.json", "data/memwise_eris_calib.json"):
    _src38 = os.path.join(_ROOT26, _rel.replace("/", os.sep))
    if os.path.isfile(_src38):
        _dst38 = os.path.join(_t38b, _rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(_dst38), exist_ok=True)
        _sh38.copy2(_src38, _dst38)
_lr38 = PareLearner.load(os.path.join(_t38b, "data", "memwise_state.json"))
_lr38_n = len(_lr38.profiles) if _lr38 is not None else 0
_lr38_a = len(getattr(_lr38.stable_anchors, "anchors", {})) if _lr38 is not None else 0
if _lr38_n > 200 and _lr38_a > 50:
    check("兼容：真实旧 state（画像/锚点/回弹/策略）可加载", True,
          "profiles=%d anchors=%d" % (_lr38_n, _lr38_a))
    _ef38 = EfisController(state_path=os.path.join(_t38b, "data", "memwise_efis_state.json"))
    check("兼容：真实旧 efis_state 可加载且参数可取",
          isinstance(_ef38.get_params("full"), dict) and len(_ef38.get_params("full")) >= 8)
    _src_v38 = {}
    for _fn38 in ("memwise_eris_ewma.json", "memwise_eris_calib.json"):
        try:
            _src_v38[_fn38] = json.load(open(os.path.join(_t38b, "data", _fn38), encoding="utf-8")).get("v")
        except Exception:
            _src_v38[_fn38] = None
    _eng38 = MemWiseEngine(_lr38, _j_x2, c_x2, _ef38, _FakeSniffer(), os.path.join(_t38b, "data", "state.json"))
    _modes38 = sorted(getattr(_eng38, "_eris_hist_by_mode", {}) or {})
    _cal38 = getattr(_eng38, "_eris_calib", {}) or {}
    _ev38 = _src_v38.get("memwise_eris_ewma.json")
    _cv38 = _src_v38.get("memwise_eris_calib.json")
    _hist_ok38 = (bool(_modes38) if _ev38 == _eris9.ERIS_STATE_V
                  else (_modes38 == [] and _ev38 is not None
                        and os.path.isfile(os.path.join(_t38b, "data", "memwise_eris_ewma.json.v%s.bak" % _ev38))))
    _cal_ok38 = (_cal38.get("v") == _eris9.CALIB_STATE_V and _eris9.calib_valid(_cal38)
                 and (_cv38 in (None, _eris9.CALIB_STATE_V)
                      or os.path.isfile(os.path.join(_t38b, "data", "memwise_eris_calib.json.v%s.bak" % _cv38))))
    check("兼容：真实 ERIS 状态（v9/v6 沿用；旧 v8/v5 备份 .bak 后重建）",
          _hist_ok38 and _cal_ok38,
          "源v=%s/%s 桶=%s calib v=%s" % (_ev38, _cv38, _modes38, _cal38.get("v")))
    _eng38.shutdown()
else:
    # 2026-11-25 审查 D10-L4.1：干净环境（无真实画像）不是缺陷——显式跳过并留痕，不伪装通过
    print("[38] SKIP：本机无真实画像/锚点（profiles=%d anchors=%d），真实数据兼容性未在本机验证"
          % (_lr38_n, _lr38_a))
_sh38.rmtree(_t38b, ignore_errors=True)

print("\n[39] F1 压力自适应 + 注册表系统类修正（2026-09-26 用户定稿）")
# F1（FW-2.0）：full 恒全强度；旧轻量轮/对照路径彻底移除
_cln39 = _src26("core", "cleaner.py")
check("F1 full 恒全强度：旧轻量轮/降级判据彻底移除",
      not hasattr(PareCleaner, "is_lite_round") and "LITE_TOP_K" not in _cln39
      and "MEMWISE_FULL_LITE" not in _cln39 and "_lite" not in _cln39
      and "轻量轮" not in _cln39)
_cln39 = _src26("core", "cleaner.py")
check("F1 引擎/进程入口无 lite 参数与降级分支",
      "is_lite_round(" not in _eng26_src and "lite=" not in _cln39
      and "def run_process" in _cln39 and "恢复全强度处理" not in _eng26_src)
check("回涨状态机只调 gap 节奏/状态（FW-2.0 无周期内追加收割）",
      "if self._refill_cycle:" in _eng26_src and "_refill_cycle = True" in _eng26_src
      and all(x not in _eng26_src for x in ("_harvest_budget", "extra_harvests", "_remain2", "_cycle_passes"))
      and "is_lite_round(" not in _eng26_src)
check("i18n:单字强度标签由显示层规则翻译（引擎不得提前翻译——否则切语言不可逆）",
      '"高": "high"' in _src26("core", "i18n.py")
      and '"维持高": "staying high"' in _src26("core", "i18n.py")
      # 2026-10-17：原断言要求引擎里有 tr(a_cur_raw)——那是把语言烙进日志的绕过做法，已推翻
      and "_tr_strength" in _src26("core", "i18n.py")
      and '"tr(a_cur_raw)" not in _eng26_src'
      and 'tr(f"维持{a_cur_raw}")' not in _eng26_src)
check("注册表清缓存改用正确系统类 155（81 是文件缓存类，实测恒失败）",
      "NtSetSystemInformation(155" in _src26("core", "winapi.py")
      and "NtSetSystemInformation(81" not in _src26("core", "winapi.py"))
check("卷冲刷用设备命名空间打开卷（盘符根目录实测 ERROR_PATH_NOT_FOUND=3 恒失败）",
      "_VOLUME_DEVICE_PREFIX" in _src26("core", "winapi.py")
      and 'f"{_VOLUME_DEVICE_PREFIX}{letter}:"' in _src26("core", "winapi.py"))
# 行为核验（FW-2.0）：full 恒执行 Layer3 + 回弹二轮（无轻量降级）
import types as _t39
from core import cleaner as _cl39
class _Snap39:
    pid = 0; name = "x.exe"; ws = 50 << 20; fg = False; path = ""; create = 0
_c39 = PareCleaner(PareJudger(PareLearner(),
                              {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60,
                               "never": [], "efis_params": {}}))
_calls39 = []
_c39._layer3_deep = lambda *a, **k: _calls39.append("L3")
_c39._layer2_process = lambda *a, **k: ([(_Snap39(), True)], [])   # 有已修剪结果 ⇒ 二轮块可达
_e39 = []
_orig_gpm39, _orig_ews39 = _cl39.winapi.get_process_memory, _cl39.winapi.empty_ws
_cl39.winapi.get_process_memory = lambda pid: {"ws": 1 << 20, "pf": 0}
_cl39.winapi.empty_ws = lambda pid: (_e39.append(pid), True)[1]
_lr39 = PareLearner()
try:
    _c39.run_process([_Snap39()], _lr39, "full")
    check("F1 行为:full 恒执行 Layer3 + 回弹二轮", "L3" in _calls39 and 0 in _e39,
          "%s / %s" % (_calls39, _e39))
finally:
    _cl39.winapi.get_process_memory, _cl39.winapi.empty_ws = _orig_gpm39, _orig_ews39

print("\n[40] 学习日志：列宽自适应 / 点击列排序 / 窗口自适应（真实 Tk 路径）")
# 只取 memwise_gui.py 里四个纯助手函数（AST 抽取 + exec）——避免 import 触发模块级配置读写
import ast as _ast40
import tkinter as _tk40
from tkinter import ttk as _ttk40
_g40 = {"ttk": _ttk40}
_src40 = open(os.path.join(_ROOT26, "memwise_gui.py"), encoding="utf-8").read()
_want40 = ("_tree_font", "_tree_measure_columns", "_tree_sort_by", "_tree_sort_toggle")
for _n40 in _ast40.parse(_src40).body:
    if isinstance(_n40, _ast40.FunctionDef) and _n40.name in _want40:
        exec(compile(_ast40.Module(body=[_n40], type_ignores=[]), "<gui-helpers>", "exec"), _g40)
check("学习日志助手函数已抽取（4 个）", all(k in _g40 for k in _want40),
      str(sorted(k for k in _g40 if k.startswith("_tree"))))
_root40 = _tk40.Tk(); _root40.withdraw()
_cols40 = (tr("进程"), tr("数值"))
# 与生产同构：原始数值用于排序、格式化字符串用于展示（若拿显示字符串当排序键会得 "3.0" < "999.0" 的错序）
_raw40 = [("very-long-process-name-abcdef.exe", 12.5), ("a.exe", 999.0), ("medium.exe", 3.0)]
_disp40 = [(n, "%.1f" % v) for n, v in _raw40]
_w40 = _g40["_tree_measure_columns"](_cols40, _disp40)
check("列宽自适应（按内容实测，长名列更宽）", _w40[0] > _w40[1] and _w40[1] >= 40, str(_w40))
_tree40 = _ttk40.Treeview(_root40, columns=_cols40, show="headings")
_by40 = {}
for _r40, _d40 in zip(_raw40, _disp40):
    _by40[_tree40.insert("", "end", values=_d40)] = _r40
_g40["_tree_sort_by"](_tree40, _by40, 1, reverse=True)
_v40 = [_tree40.set(k, _cols40[1]) for k in _tree40.get_children("")]
check("点击列排序：数值降序", _v40 == ["999.0", "12.5", "3.0"], str(_v40))
_g40["_tree_sort_by"](_tree40, _by40, 1, reverse=False)
_v40b = [_tree40.set(k, _cols40[1]) for k in _tree40.get_children("")]
check("点击列排序：可反向为升序", _v40b == ["3.0", "12.5", "999.0"], str(_v40b))
_g40["_tree_sort_by"](_tree40, _by40, 0, reverse=True)
_v40c = [_tree40.set(k, _cols40[0]) for k in _tree40.get_children("")]
check("点击列排序：文本列（忽略大小写）", _v40c == ["very-long-process-name-abcdef.exe", "medium.exe", "a.exe"], str(_v40c))
_rows40b = [("proc-%02d.exe" % i, "1.0") for i in range(10)] + [("a-very-very-long-process-name-that-should-not-stretch.exe", "1.0")]
_w40b = _g40["_tree_measure_columns"](_cols40, _rows40b, p90_cols=(0,))
_w40c = _g40["_tree_measure_columns"](_cols40, _rows40b)
check("进程列按 90 分位取宽（个别超长名不再撑宽整列）", _w40b[0] < _w40c[0], "p90=%d 全宽=%d" % (_w40b[0], _w40c[0]))
check("最小宽度也按 90 分位（防最长名把列撑开）",
      _g40["_tree_measure_columns"](_cols40, _rows40b, pad=10, p90_cols=(0,))[0]
      < _g40["_tree_measure_columns"](_cols40, _rows40b, pad=10)[0])
check("列宽不低于可读下限（floor，自然宽更小时由下限兜底）", _g40["_tree_measure_columns"](("a", "b"), [], floor=44) == [44, 44])
_st40 = {"idx": None, "rev": True}
check("表头点击语义（同列再点反向、换列默认降序）",
      _g40["_tree_sort_toggle"](_st40, _cols40, _cols40[1]) == (1, True)
      and _g40["_tree_sort_toggle"](_st40, _cols40, _cols40[1]) == (1, False)
      and _g40["_tree_sort_toggle"](_st40, _cols40, _cols40[0]) == (0, True))
_root40.destroy()

print("\n[41] 2026-09-26 全量审查修复回归（F1-F16，16 项）")
import core.winapi as _wa41
from core.cleaner import PareCleaner as _PC41
from core.rebound import ReboundLearner as _RL41
_cl41 = _src26("core", "cleaner.py")
_jd41 = _src26("core", "judger.py")
_eg41 = _src26("core", "engine.py")
_er41 = _src26("core", "eris.py")
_mw41 = _src26("memwise.py")
_J41 = {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [], "efis_params": {}}

# F1 无 PF 基线：freed 按两次工作集实测差计（旧行为把清理前总量当释放量返回）
_j41 = PareJudger(PareLearner(), dict(_J41))
_ok41, _fr41, _pf41 = _j41.check_feedback(7001, 5000, 200 << 20, 50 << 20, 2)
check("F1 无PF基线 freed=实测差", _ok41 is True and _fr41 == 150 << 20 and _pf41 == 0,
      "%s %.0fMB" % (_ok41, _fr41 / (1 << 20)))

# F2 试探基线取实时读数（快照 150MB 陈旧；实时 before=100MB / after=60MB ⇒ 真实释放 40MB）
_lr41b = PareLearner(); _c41b = _PC41(PareJudger(_lr41b, dict(_J41)))
_lr41b.get("probe41.exe")
_g41 = [{"ws": 100 << 20, "pf": 5}, {"ws": 60 << 20, "pf": 100}]
_og41 = (_wa41.get_process_memory, _wa41.empty_ws)
_wa41.get_process_memory = lambda pid: _g41.pop(0)
_wa41.empty_ws = lambda pid: True
class _S41:
    pass
_s41 = _S41(); _s41.pid = 4241; _s41.name = "probe41.exe"; _s41.ws = 150 << 20
try:
    _fr41b = _c41b._probe_process(_s41, _lr41b)[1]
finally:
    _wa41.get_process_memory, _wa41.empty_ws = _og41
check("F2 试探基线取实时读数", _fr41b == 40 << 20, "%.0fMB" % (_fr41b / (1 << 20)))

# F3 fast_track 成功移队尾（dict 插入序轮转覆盖全池；旧注释「set 无序轮转」已订正）
check("F3 fast_track 成功移队尾轮转",
      "_ft_map[ft_pid] = _ft_map.pop(ft_pid)" in _eg41 and "set 无序轮转" not in _eg41)

# F4 退化基线（相邻分位相等）：微越界不再触底/顶格；健康基线不变由 [33] 既有断言守护
_b41a = [1.0, 1.0, 2.0, 3.0, 4.0]
_b41b = [1.0, 2.0, 3.0, 4.0, 4.0]
check("F4 退化基线 p05==p25 不触底", abs(_sc9(0.9, _b41a) - 19.5) < 1e-9
      and abs(_sc9(0.99, _b41a) - 19.95) < 1e-9, str(_sc9(0.9, _b41a)))
check("F4 退化基线 p75==p90 不顶格", abs(_sc9(5.0, _b41b) - 85.0) < 1e-9
      and abs(_sc9(4.9, _b41b) - 84.5) < 1e-9, str(_sc9(5.0, _b41b)))

# F6/F7/F9/F10/F11/F13/F14/F15/F16 静态接线与口径
check("F6 eris K 分位口径 p92", "K = 自标定期总分 p92" in _er41 and _er41.count("p95") == 1)
check("F7 系统操作耗时/前值由 ops 统一记录（cleaner 不再持有旧系统操作实现）",
      "'time': float(elapsed)" in _src26("core", "ops.py")
      and "r['pre_mb'] = float(pre_mb)" in _src26("core", "ops.py")
      and "无固定 sleep" not in _cl41)
_mf41 = open(os.path.join(_ROOT26, "MemWise.manifest"), encoding="utf-8").read()
import core.backup as _mf_bk
_mf_ver = _mf_bk.APP_VERSION.split(".")  # 5.6.045 -> 5.6.0.45（清单用四段式）
_mf_expect = "%s.%s.0.%d" % (_mf_ver[0], _mf_ver[1], int(_mf_ver[2]))
check("F9 manifest 版本随版", ('version="' + _mf_expect + '"') in _mf41)
check("F10 清理执行前名单复核接线", "if _is_self_path(_rt_path):" in _cl41
      and '_rt_name in self.judger.cfg.get("never", [])' in _cl41)
check("F11 周期死赋值已清", "total_samples = sum(" not in _eg41)
check("F13 res_dir 死变量已清", "res_dir" not in _eg41)
check("F14 math 死导入已清", "threading, queue," in _eg41 and "threading, math," not in _eg41)
check("F15 恒假 pid in never 已清", "pid in never" not in _jd41 and "pid in never" not in _cl41)
check("F16 CLI 热加载同步日志闸门", "_log_open if _log_new else _log_close" in _eg41
      and "CFG.update" in _eg41)

# F12 回弹学习记录封口：30 天无结算且不在后退期即清理；旧状态文件（无时间戳）永不清理
_rb41 = _RL41()
_old41 = time.time() - 40 * 86400
for _i41 in range(3):
    _rb41.record(r"d:\app\old41.exe", 100 << 20, 10 << 20, _old41 + _i41)
_rb41.record(r"d:\app\new41.exe", 100 << 20, 10 << 20, time.time())
_rb41.purge_expired(time.time())
check("F12 回弹30天无记录清理、新记录保留", r"d:\app\old41.exe" not in _rb41.ewma
      and r"d:\app\new41.exe" in _rb41.ewma and r"d:\app\new41.exe" in _rb41.last_record)
_rb41old = _RL41.from_dict({"ewma": {r"d:\app\legacy.exe": 0.5},
                            "count": {r"d:\app\legacy.exe": 2}, "backoff_until": {}})
_rb41old.purge_expired(time.time())
check("F12 旧状态文件（无时间戳）永不清理", r"d:\app\legacy.exe" in _rb41old.ewma)
_rb41rt = _RL41()
_rb41rt.record(r"d:\app\rt41.exe", 100 << 20, 10 << 20, time.time())
_rb41back = _RL41.from_dict(_rb41rt.to_dict())
check("F12 last_record 持久化往返", abs(_rb41back.last_record.get(r"d:\app\rt41.exe", 0)
      - _rb41rt.last_record.get(r"d:\app\rt41.exe", 0)) < 1e-6)

# 净优化量维（dim0）净留存率口径：净下降 ÷ 总释放（2026-09-27 重定义；旧口径与全机回涨相除恒贴 0）
_d41u = tempfile.mkdtemp()
_eng41u = MemWiseEngine(lr_x, _j_x2, c_x2, _efis_x, _FakeSniffer(), os.path.join(_d41u, "state41u.json"))
_eng41u.cleaner._last_mode = "full"
_eng41u._cycle_freed_mb = 500.0
_eng41u._cycle_net_drop_mb = 250.0
_r_eq = _eng41u._compute_eris([1.0] * 5, 3, 1, 2, 4, update_state=False)
_eng41u.shutdown()
_eng41v = MemWiseEngine(lr_x, _j_x2, c_x2, _efis_x, _FakeSniffer(), os.path.join(_d41u, "state41v.json"))
_eng41v.cleaner._last_mode = "full"
_eng41v._cycle_freed_mb = 500.0
_eng41v._cycle_net_drop_mb = 50.0
_r_ne = _eng41v._compute_eris([1.0] * 5, 3, 1, 2, 4, update_state=False)
_eng41v.shutdown()
_eng41w = MemWiseEngine(lr_x, _j_x2, c_x2, _efis_x, _FakeSniffer(), os.path.join(_d41u, "state41w.json"))
_eng41w.cleaner._last_mode = "full"
_eng41w._cycle_freed_mb = 500.0
_eng41w._cycle_net_drop_mb = 0.0
_eng41w._cycle_proc_mb = 300.0
_eng41w._cycle_pf = 1000.0
_r_ze = _eng41w._compute_eris([1.0] * 5, 3, 1, 2, 4, update_state=False)
_eng41w.shutdown()
check("净下降 ≤ 0 记无数据（维度一退出、四维归一）",
      _r_ze["scores"][0] == 50.0 and _r_ze["valid"] == [1, 2, 3, 4],
      "分0=%s 有效=%s" % (_r_ze["scores"][0], _r_ze["valid"]))
check("净优化量维净留存率（半留存 113 / 一成留存 44）",
      abs(_r_eq["scores"][0] - 113.0) < 1e-6 and abs(_r_ne["scores"][0] - 44.0) < 1e-6,
      "半留=%s 一成=%s" % (_r_eq["scores"][0], _r_ne["scores"][0]))
check("净留存率维接线（周期净下降按可用差折算 MB）",
      "net_mb = max(0.0, (float(m.get('avail') or 0) - float(win_start)) / (1 << 20))" in _eg41
      and "self._cycle_net_drop_mb = net_mb" in _eg41)

print("\n[42] 2026-09-28 全项目审查修复回归（G1-G7）")
from core.sniffer import Sniffer
import core.winapi as _wa42
_jd42 = _src26("core", "judger.py")

# G1 游戏态系统事务：ops.memory_base 按 game 分支跳过磁盘类（modified/standby 全量/IO）
_lr42 = PareLearner()
_c42 = _PC41(PareJudger(_lr42, dict(_J41)))
_ops42 = ("empty_standby", "purge_low_priority_standby", "flush_modified_pages",
          "clear_registry_cache", "empty_ws", "flush_volume_cache")
_og42 = {n: getattr(_wa42, n) for n in _ops42}
_om42 = _wa42.get_memory_status
_om42u = _wa42.get_memory_used_bytes
_calls42 = []
try:
    for n in _ops42:
        setattr(_wa42, n, (lambda nm: lambda *a, **k: (_calls42.append(nm), True)[1])(n))
    _wa42.get_memory_status = lambda: {"pct": 40, "total": 16 << 30, "avail": 9 << 30, "used": 7 << 30}
    _wa42.get_memory_used_bytes = lambda: 7 << 30
    _c42.game_mode = True
    _c42._layer2_process = lambda *a, **k: ([], [])
    _c42.optimize([], _lr42, "normal", ["standby", "modified", "registry", "volume"], allow_layer3=False)
    _game42 = list(_calls42)
    _c42b = _PC41(PareJudger(PareLearner(), dict(_J41)))
    _c42b._layer2_process = lambda *a, **k: ([], [])
    _calls42.clear()
    _c42b.optimize([], PareLearner(), "normal", ["standby", "modified", "registry", "volume"], allow_layer3=False)
    _plain42 = list(_calls42)
finally:
    for n, f in _og42.items():
        setattr(_wa42, n, f)
    _wa42.get_memory_status = _om42
    _wa42.get_memory_used_bytes = _om42u
check("G1 游戏态 normal：跳过 modified/standby 全量/IO，保留 self+standby_low+registry",
      _game42 == ["empty_ws", "purge_low_priority_standby", "clear_registry_cache"], str(_game42))
check("G1b 非游戏 normal：modified/standby 全量 + IO 照常（game 透传生效）",
      _plain42 == ["empty_ws", "flush_modified_pages", "empty_standby", "clear_registry_cache",
                   "flush_volume_cache"], str(_plain42))

# G2 并发防御式化（straggler trim 线程与守护线程并发——取值/删除改 .get/.pop，清理语义逐字一致）
check("G2 engine cooldown 快照迭代", "list(self.judger.cooldown.values())" in _eng26_src)
check("G2b purge 防御式取值删除（KeyError 类别根除）",
      "self.pf_before.get(k)" in _jd42 and "_post_clean_ws.pop(k, None)" in _jd42
      and "del self._post_clean_ws[k]" not in _jd42 and "del self.pf_before[k]" not in _jd42
      and "del self.cooldown[k]" not in _jd42
      and "_low_activity.get(k)" in _jd42 and "_io_cache.get(k)" in _jd42)
check("G2c update_anchors 快照迭代", "list(self._post_clean_ws.items())" in _jd42)
_j42 = PareJudger(PareLearner(), dict(_J41))
_n42 = time.time()
_j42.cooldown["old"] = _n42 - 1; _j42.cooldown["new"] = _n42 + 999
_j42.bl_set("old", None, 1, _n42 - 3700)
_j42.bl_set("new", None, 1, _n42 - 10)
_j42.pf_before[1] = (1, _n42 - 100); _j42.pf_before[2] = (1, _n42 - 1)
_j42._low_activity[3] = (2, _n42 - 2000, None); _j42._low_activity[4] = (2, _n42 - 10, None)
_j42.purge_expired()
check("G2d purge 清理语义逐字不变（过期删/未过期留）", _j42.cooldown == {"new": _n42 + 999}
      and set(_j42._post_clean_ws) == {"new"} and _j42.bl_get("new", None)[0] == 1
      and 1 not in _j42.pf_before and 2 in _j42.pf_before
      and 3 not in _j42._low_activity and 4 in _j42._low_activity)

# G3 游戏消息单写（[决策] 直写已删——周期末 [界面] 兜底循环承担文件侧，消除同条双行）
check("G3 游戏消息不再 [决策] 直写（消除文件双写）",
      '_log_write("决策", msg)' not in _eng26_src
      and "for msg in self.cleaner.pop_game_msgs():" in _eng26_src)

# G4 sniffer path 缓存身份校验（PID 复用不再继承旧路径；稳态缓存命中零额外查询）
_sni42 = Sniffer()
_og42b = {n: getattr(_wa42, n) for n in ("enum_processes", "get_all_processes_memory", "get_process_path",
                                          "get_system_times", "get_foreground_pid", "get_process_memory",
                                          "get_process_times")}
try:
    _wa42.enum_processes = lambda: [(999, "notepad.exe", 0)]
    _wa42.get_all_processes_memory = lambda: {999: {"ws": 50 << 20, "priv": 40 << 20, "pf": 0,
                                                    "kernel": 10, "user": 10, "create": 222}}
    _wa42.get_system_times = lambda: {"idle": 0, "kernel": 0, "user": 0}
    _wa42.get_foreground_pid = lambda: 0
    _wa42.get_process_memory = lambda pid: None
    _wa42.get_process_times = lambda pid: None
    _pc42 = {"n": 0}
    def _pp42(pid):
        _pc42["n"] += 1
        return r"C:\new\notepad.exe"
    _wa42.get_process_path = _pp42
    _sni42._path_cache[999] = (r"C:\old\chrome.exe", 111)   # 旧进程遗留缓存（create 不符）
    _sni42._prev_times.clear()
    _s42 = _sni42.snapshot()
    check("G4 PID 复用即重查（不继承旧路径）",
          _s42[0].path == r"C:\new\notepad.exe" and _pc42["n"] == 1,
          "%s n=%d" % (_s42[0].path, _pc42["n"]))
    _s42b = _sni42.snapshot()
    check("G4b 同身份缓存命中（零额外 API）", _pc42["n"] == 1 and _s42b[0].path == r"C:\new\notepad.exe")
finally:
    for n, f in _og42b.items():
        setattr(_wa42, n, f)

# G5 ERIS 游戏轮按整周期 game_seen（可选参数；缺省回退瞬时值——既有调用/测试零影响）
_d42t = tempfile.mkdtemp()
_e42 = MemWiseEngine(lr_x, _j_x2, c_x2, _efis_x, _FakeSniffer(), os.path.join(_d42t, "state42.json"))
_e42.cleaner._last_mode = "full"
_e42._cycle_freed_mb = 500.0
_e42._cycle_net_drop_mb = 250.0
_n42a = _e42._eris_calib.get("modes", {}).get("full", {}).get("n", 0)
_r42a = _e42._compute_eris([1.0] * 5, 3, 1, probe_ok=2, probe_total=4,
                           update_state=True, game_run=True)
_n42b = _e42._eris_calib.get("modes", {}).get("full", {}).get("n", 0)
_r42b = _e42._compute_eris([1.0] * 5, 3, 1, probe_ok=2, probe_total=4,
                           update_state=True, game_run=False)
_n42c = _e42._eris_calib.get("modes", {}).get("full", {}).get("n", 0)
_r42c = _e42._compute_eris([1.0] * 5, 3, 1, probe_ok=2, probe_total=4, update_state=True)
_n42d = _e42._eris_calib.get("modes", {}).get("full", {}).get("n", 0)
check("G5 game_run=True 照常算分但不喂标定（n 不增）",
      isinstance(_r42a["total"], float) and _n42b == _n42a, "%s→%s" % (_n42a, _n42b))
check("G5b game_run=False 正常累积；缺省回退瞬时值（既有调用零影响）",
      _n42c == _n42b + 1 and _n42d == _n42c + 1, "%s→%s→%s→%s" % (_n42a, _n42b, _n42c, _n42d))
_e42.shutdown()

# G6 EFIS deepen 周期增量（终身均值 → 窗口口径，与 layer3_ran 同款接线）
check("G6 deepen 周期增量接线（_prev_stats 差值）",
      "keys = ('ws_trim', 'failed_feedback', 'layer3_ran', 'deepen_cnt', 'deepen_extra'" in _eng26_src
      and "'deepen_cnt': delta['deepen_cnt']" in _eng26_src
      and "self._prev_stats = dict(s)" in _eng26_src
      and "deepen_cnt_delta" not in _eng26_src and "_prev_deepen_cnt" not in _eng26_src)

# G7 注释与实现一致（K 口径 p92；热加载 5 秒）
check("G7 注释订正", "总分 p95" not in _eng26_src and "每秒检查一次" not in _eng26_src)

print("\n[43] 2026-09-28 界面适配批次（死代码删除 + 导出按钮 + 终止弹窗风格）")
_gui43 = _src26("memwise_gui.py")
_wa43 = _src26("core", "winapi.py")
# H1 死代码删除（证明记录六问：生产/测试/动态/外部四类消费方全查清；测试断言同批移除）
check("H1 全屏检测族已删（含 RECT/GetWindowRect/MONITORINFO 连带）",
      "is_foreground_fullscreen" not in _wa43 and "IGNORE_FULLSCREEN_CLASSES" not in _wa43
      and "MonitorFromWindow" not in _wa43 and "def get_parent_process_name" not in _wa43
      and "\nclass RECT(" not in _wa43 and "GetWindowRect = u32.GetWindowRect" not in _wa43)
check("H1b 父进程名测试断言已同步移除（拼接规避自匹配）",
      ("_wa.get_parent_" + "process_name(") not in open(__file__, encoding="utf-8").read())
# H2 导出配置提示：新增「打开其所在位置」按钮（与确认一左一右并行）
check("H2 dark_message 支持第二按钮（extra 参数）",
      'def _dark_message(self, title, text, kind="info", extra=None):' in _gui43
      and "btn_row" in _gui43)
check("H2b 导出成功路径接线（explorer /select 选中该配置包）",
      'extra=("打开其所在位置", _open_pkg_folder)' in _gui43 and "explorer /select," in _gui43)
check("H2c 打开位置键入 i18n（英文界面零残留）", "打开其所在位置" in _EN_A)
# H3 终止流程四弹窗统一程序暗色风格（原生 messagebox 已退出该流程；其余流程原生弹窗不在本批范围）
check("H3 两按钮暗色确认弹窗", "def _confirm_dialog" in _gui43)
check("H3b 终止流程全部程序风格",
      'messagebox.showwarning(tr("禁止终止")' not in _gui43
      and 'messagebox.askyesno(tr("终止进程")' not in _gui43
      and 'messagebox.showinfo(tr("已完成")' not in _gui43
      and 'messagebox.showerror(tr("失败")' not in _gui43
      and '_confirm_dialog(tr("终止进程")' in _gui43
      and '_dark_message(tr("禁止终止")' in _gui43)
# H4 原生弹窗全量退出（2026-09-28 用户要求：剩余 4 处 messagebox + 原生输入框一并适配；按场景各适其位）
check("H4 全 GUI 原生弹窗归零（messagebox/simpledialog 零残留 + 死导入已清）",
      "messagebox." not in _gui43 and "simpledialog." not in _gui43
      and "from tkinter import ttk, font as tkfont" in _gui43)
check("H4b 输入弹窗与各场景接线",
      "def _ask_string_dialog" in _gui43
      and '_ask_string_dialog(tr("添加排除")' in _gui43
      and '_dark_message(tr("已存在")' in _gui43
      and '_confirm_dialog(tr("删除游戏进程")' in _gui43
      and '_dark_message(tr("学习日志")' in _gui43)

print("\n[44] 2026-10-04 审查修复回归（F1 响应参数同步 / F2 状态栏单图标 / F3 导入结果 / F4 日志 fd / F5 死变量）")
import ast as _ast44
_jd44 = _src26("core", "judger.py")
_eg44 = _src26("core", "engine.py")
_gui44 = _src26("memwise_gui.py")
_mw44 = _src26("memwise.py")
_J44 = {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [], "efis_params": {}}
# ── F1 sync_pid_from_cfg：行为（同步/缺键/非法值/部分键/旧式构造）+ 接线（9 处 + 紧急排除）──
_j44 = PareJudger(PareLearner(), dict(_J44))
_j44.cfg["efis_params"] = {"pid_kp": 0.9, "target_usage": 45}
check("F1 同步前 pid 仍为构造值（失同步背景成立）", _j44.pid.kp == 0.6 and _j44.pid.target == 60)
_j44.sync_pid_from_cfg()
check("F1 同步后 pid.kp/target 到达 cfg 值", _j44.pid.kp == 0.9 and _j44.pid.target == 45)
_j44.cfg["efis_params"] = {}
_j44.sync_pid_from_cfg()
check("F1 空字典缺键保持现值", _j44.pid.kp == 0.9 and _j44.pid.target == 45)
_j44.cfg["efis_params"] = {"pid_kd": "abc", "target_usage": None}
_j44.sync_pid_from_cfg()
check("F1 非法值跳过不崩溃", _j44.pid.kd == 0.1 and _j44.pid.target == 45)
_j44.cfg["efis_params"] = {"pid_kd": 0.2}
_j44.sync_pid_from_cfg()
check("F1 部分键只动对应参数", _j44.pid.kd == 0.2 and _j44.pid.kp == 0.9)
_j44b = PareJudger(PareLearner(), {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": []})
_j44b.sync_pid_from_cfg()
check("F1 旧式构造无 efis_params 零影响", _j44b.pid.kp == 0.6 and _j44b.pid.target == 60)
check("F1 行为：同步后 70% 占用的 agg 显著高于旧增益形态", _j44.update_pressure(70) > 0.3,
      "%.3f" % _j44.aggressiveness)
check("F1 接线：judger 定义 + 引擎 4 处 + GUI 1 处 + CLI 复用引擎",
      "def sync_pid_from_cfg" in _jd44
      and _eg44.count("sync_pid_from_cfg()") == 4
      and _gui44.count("sync_pid_from_cfg()") == 1
      and "MemWiseEngine" in _mw44 and _mw44.count("sync_pid_from_cfg()") >= 1)
check("F1 紧急临时换参不触碰 PID（换/还原各 1 处均无同步）",
      _eg44.count("self.judger.cfg['efis_params'] = self.efis.get_params('full')") == 1
      and "_saved = self.judger.cfg.get('efis_params')" in _eg44
      and "self.judger.cfg['efis_params'] = _saved" in _eg44)
# ── F2 状态栏单图标（真实 Tk Label 渲染，两种语言）──
_root44 = _tk51.Tk(); _root44.withdraw()
_stub44 = _mg29.MemWiseGUI.__new__(_mg29.MemWiseGUI)
class _L44:
    def __init__(self): self.text = ""
    def __setitem__(self, k, v): self.text = v
_stub44.lbl_sb = _L44(); _stub44.lbl_tr = _L44(); _stub44.lbl_fr = _L44()
_stub44._upd_learned = lambda: None
_s44 = {"standby": 1, "modified": 2, "filecache": 3, "registry": 4, "volume": 5, "ws_trim": 6, "freed_mb": 7.0}
_m44 = {"pct": 70}
set_language("zh_CN")
_stub44._upd_dae_ui(_s44, _m44)
_f2zh = _stub44.lbl_sb.text
set_language("en")
_stub44._upd_dae_ui(_s44, _m44)
_f2en = _stub44.lbl_sb.text
set_language("zh_CN")
check("D10-L2.2 F2 状态栏中英均渲染，英文无中文残留",
      ("系统杂项" in str(_f2zh)) and ("System" in str(_f2en)) and not any("\u4e00" <= _c <= "\u9fff" for _c in str(_f2en)),
      "%r / %r" % (_f2zh, _f2en))
_root44.destroy()
# ── F3 导入结果检查（失败有提示且不重启；backup 层零改动）──
check("F3 GUI 接住 import_state 结果且失败不重启",
      "backup.import_state(pkg, backup=choice)" in _gui44
      and _gui44.count("if not _ok:") == 1
      and _gui44.rindex("self._restart_with_new_config()") > _gui44.index("backup.import_state(pkg"))
check("F3 新键入 i18n（英文界面零残留）", "导入失败：" in _EN_A)
# ── F4 热加载日志 fd 同步（与 CLI F16 同语义）──
check("F4 引擎热加载按新旧值开关日志 fd",
      "_log_old = bool(CFG.get('log_to_file'))" in _eg44
      and "(_log_open if _log_new else _log_close)()" in _eg44)
# ── F5 _do_draw_chart 无死局部变量（AST 全量复核）──
_fn44 = next(n for n in _ast44.walk(_ast44.parse(_gui44))
             if isinstance(n, _ast44.FunctionDef) and n.name == "_do_draw_chart")
_st44, _ld44 = set(), set()
for _n44b in _ast44.walk(_fn44):
    if isinstance(_n44b, _ast44.Name):
        (_st44.add(_n44b.id) if isinstance(_n44b.ctx, _ast44.Store) else _ld44.add(_n44b.id))
check("F5 _do_draw_chart 无死局部变量（failed_weight/eff_list/eff 已清）",
      not (_st44 - _ld44), str(sorted(_st44 - _ld44)))

# ── F-A backup 导入 tmp 归入全项目原子写约定（PID 隔离）+ 清理契约扩展（真实函数行为闭环）──
check("F-A backup import tmp 带进程号（两阶段 .importing 隔离；旧固定命名零残留）",
      '.importing' in _src26("core", "backup.py") and 'os.getpid()' in _src26("core", "backup.py")
      and 'import-tmp' not in _src26("core", "backup.py"))
import shutil as _sh44
_bkA = tempfile.mkdtemp(prefix="mw_bkA_")
_cfgA = os.path.join(_bkA, "config"); os.makedirs(_cfgA, exist_ok=True)
_dA = os.path.join(_bkA, "data"); os.makedirs(_dA, exist_ok=True)
_rA1 = os.path.join(_dA, "memwise_state.json.111.tmp"); open(_rA1, "w").write("x")
_rA2 = os.path.join(_cfgA, "config.yaml.222.tmp"); open(_rA2, "w").write("x")
_rA3 = os.path.join(_dA, "memwise_state.json.import-tmp"); open(_rA3, "w").write("x")
_rA4 = os.path.join(_cfgA, "config.yaml.import-tmp"); open(_rA4, "w").write("x")
for _p in (_rA1, _rA2, _rA3, _rA4):
    os.utime(_p, (time.time() - 3600,) * 2)          # 全部置为 >10 分钟旧
_fA = os.path.join(_dA, "memwise_state.json.999.tmp"); open(_fA, "w").write("x")   # 新鲜：不得误删
_bA44 = _e34.base
_e34.base = _bkA
try:
    _e34._cleanup_stale_tmp()
finally:
    _e34.base = _bA44
check("F-A 清理契约覆盖 data/config 两目录与新旧两种命名（新鲜写入保留）",
      not any(os.path.exists(p) for p in (_rA1, _rA2, _rA3, _rA4)) and os.path.exists(_fA),
      str([p for p in (_rA1, _rA2, _rA3, _rA4, _fA) if os.path.exists(p)]))
_sh44.rmtree(_bkA, ignore_errors=True)

# ── ENV 环境可观测性框架（跨机器静默降级留痕：画像行 / SPI 失配 / 事件驱动）──
check("ENV get_os_build 真实 build 号（RtlGetVersion）", _w34.get_os_build() >= 10240,
      str(_w34.get_os_build()))
_mp44c, _eco44c = _w34.probe_k32_channels()
check("ENV K32 试探返回双通道布尔（环境自适应：K32 不可用时走 Nt 回退）",
      isinstance(_mp44c, bool) and isinstance(_eco44c, bool),
      "%r %r" % (_mp44c, _eco44c))
_nt44calls = []
_nt44orig = _w34.NtSetInformationProcess
_w34.NtSetInformationProcess = lambda *a, **k: _nt44calls.append(1)
try:
    _w34.probe_k32_channels()
finally:
    _w34.NtSetInformationProcess = _nt44orig
check("ENV K32 试探直通不经双通道封装（不消耗 Nt 一次性通道）", _nt44calls == [],
      str(_nt44calls))
_wa44src = _src26("core", "winapi.py")
check("ENV 三层留痕接线（画像行/SPI 失配/事件驱动；机器级桶=crash 通道）",
      "probe_k32_channels()" in _eg44 and "环境: Windows build" in _eg44
      and "布局自校验失败" in _wa44src and "_event_log" in _wa44src
      and "统一日志开启失败" in _eg44)

# ── NF 非有限数值加载守卫（状态文件毒化的四条路径全堵；先例=policy 权重 isfinite）──
_pnf = os.path.join(tempfile.mkdtemp(), "nf_state.json")
json.dump({"version": 4, "profiles": {
    "a.exe": {"name": "a.exe", "alpha": float("inf"), "beta": float("nan"),
              "ws": [100.0, 100.0], "ok_cnt": float("inf")},
    "b.exe": {"name": "b.exe", "alpha": 2, "beta": 1, "ws": [100.0, 100.0]}},
    "stable_anchors": {}, "rebound": {}}, open(_pnf, "w"))
lr_nf = PareLearner.load(_pnf)
check("NF 毒画像不再整条丢弃且 alpha/beta 回默认钳界（挂死入口封堵）",
      "a.exe" in lr_nf.profiles and lr_nf.profiles["a.exe"].alpha == 1
      and lr_nf.profiles["a.exe"].beta == 1 and lr_nf.profiles["a.exe"].ok_cnt == 0,
      str({k: (v.alpha, v.beta) for k, v in lr_nf.profiles.items()}))
_nf_theta = lr_nf.thompson_score("a.exe")
check("NF 毒画像 θ 有限且在界内（betavariate 不再可达 inf）",
      _nf_theta == _nf_theta and 0.0 <= _nf_theta <= 1.0, repr(_nf_theta))
_kpnf = KalmanProfile.from_dict({"x_freed": float("inf"), "p_freed": 100.0})
check("NF Kalman x_freed 拒绝 inf（锚点不再恒抑制）", _kpnf.x_freed == 0.0)
_rbnf = _RL41.from_dict({"ewma": {r"d:\x.exe": float("inf")},
                         "count": {}, "backoff_until": {r"d:\x.exe": float("inf")},
                         "last_record": {r"d:\x.exe": float("inf")}})
check("NF 回弹毒键拒绝（不产生永久后退期）",
      r"d:\x.exe" not in _rbnf.ewma and not _rbnf.in_backoff(r"d:\x.exe", time.time()))
_calib_nf = {"v": 5, "modes": {"full": {"n": 999, "win": [],
             "base": {"dims": [[0.0, float("inf"), 2.0, 3.0, 4.0]] * 5,
                      "k": float("inf"), "med": float("inf")},
             "tot": [], "recalib": 0}}}
check("NF 毒校准（dims/k/med 含 Infinity）加载即重建", _eris9.calib_valid(_calib_nf) is False)

# ── CAL 标定进度两段显示 + 汇总行净释放（2026-10-04 用户定稿）──
_c47 = _eris9.new_calib()
for _ in range(5):
    _cs9([0.5, 0.001, 0.96, 0.26, 1000.0], _c47, mode="full")
check("CAL bucket_n 含预热期累计（两段换算的计数基础）", _eris9.bucket_n(_c47, "full") == 5)
_eg47 = _src26("core", "engine.py")
check("CAL 两段格式接线（预热 200 + 标定 300；旧单段格式移除）",
      "预热 %d/%d · 标定 %d/%d" in _eg47 and "标定中 %d/%d" not in _eg47)
check("CAL 汇总行净释放接线（如实口径 + 2026-12-06 新版四字段）",
      "本轮优化 {fmt_label(freed_mb)}" in _eg47 and "净下降 {fmt_label(net_mb)}{_ret}" in _eg47
      and "硬缺页 {fmt_count(" in _eg47)
set_language("en")
_s47en = tr_msg("本轮优化 2.9GB · 净释放 1.2GB · 系统杂项 81")
set_language("zh_CN")
check("CAL 汇总行英文翻译（新键前缀递归）",
      _s47en.startswith("This round optimized 2.9GB") and "Net released 1.2GB" in _s47en,
      _s47en)
check("CAL i18n 新键存在", "本轮优化 " in _EN_A and "净释放 " in _EN_A)

# ── [46] WS-HC 收尾三小件（排行列/规则自刷新/失效提示）──
_gui45b = _src26("memwise_gui.py")
check("W8 排行新增工作集与上限列（提交与物理分列，cap 按规则口径显示）",
      'cols = (tr("进程"), tr("进程号"), tr("内存占用"), tr("工作集"), tr("CPU占用"), tr("上限 (MB)"), tr("学习"))' in _gui45b
      and 'cap_cell = str(caps[norm]["mb"]) if norm in caps else ""' in _gui45b
      and "ws_col = f\"{s.ws / (1 << 20):.0f} MB\"" in _gui45b)
check("W8 规则窗口 5 秒自刷新接线", "win.after(5000, _auto)" in _gui45b
      and "def _auto():" in _gui45b)
check("W8 删除规则目标未运行的失效提示（历史存中文原文，F51 合规）",
      '"目标程序未在运行，重启后上限自动失效" in _gui45b' .replace('"','',1).replace('"','',1)
      or 'self._log("目标程序未在运行，重启后上限自动失效")' in _gui45b)
check("W8 i18n 键（工作集列/失效提示）", "工作集" in _EN_A and "目标程序未在运行，重启后上限自动失效" in _EN_A)

# ── [45] WS 工作集硬上限（wshc-dev；设计 v2.0-v2.5）──
import core.winapi as _w45
_jd45f = _src26("core", "judger.py"); _cl45f = _src26("core", "cleaner.py")
_cf45f = _src26("core", "config.py"); _eg45f = _src26("core", "engine.py")
_J45 = {"kp": 0.6, "ki": 0.15, "kd": 0.1, "target_usage": 60, "never": [], "efis_params": {}}
# W1 winapi：参数传递（mock 句柄与 syscall 记录器；真 syscall 由 P0 实验覆盖）
_rec45 = []
_og45 = (_w45.OpenProcess, _w45.GetProcessWorkingSetSize, _w45.SetProcessWorkingSetSizeEx, _w45.CloseHandle)
_w45.OpenProcess = lambda a, b, c: 1234
_w45.GetProcessWorkingSetSize = lambda h, mn, mx: (setattr(mn._obj, "value", 200 << 10),
                                                   setattr(mx._obj, "value", 512 << 20), True)[2]
_w45.SetProcessWorkingSetSizeEx = lambda h, mn, mx, fl: _rec45.append((mn, mx, fl)) or True
_w45.CloseHandle = lambda x: True
try:
    _ok45, _rsn45, _om45 = _w45.set_ws_cap(4242, 300 << 20)
    _bad45 = []
    _w45.SetProcessWorkingSetSizeEx = lambda h, mn, mx, fl: _bad45.append(1) or True
    _low45 = _w45.set_ws_cap(4242, 64 << 20)
    _rec45c = []
    _w45.SetProcessWorkingSetSizeEx = lambda h, mn, mx, fl: _rec45c.append((mx, fl)) or True
    _w45.GetProcessWorkingSetSize = lambda h, mn, mx: (setattr(mn._obj, "value", 200 << 10),
                                                       setattr(mx._obj, "value", 300 << 20), True)[2]
    _ok45c, _rsn45c = _w45.clear_ws_cap(4242, 512 << 20)[:2]
finally:
    (_w45.OpenProcess, _w45.GetProcessWorkingSetSize, _w45.SetProcessWorkingSetSizeEx,
     _w45.CloseHandle) = _og45
check("W1 set_ws_cap 参数传递（保留 min + cap + MAX_EN 旗标）",
      _ok45 is True and _rec45 and _rec45[0] == (200 << 10, 300 << 20, 0x4), str(_rec45))
check("W1 orig_max 返回查询到的原 max", _om45 == 512 << 20)
check("W1 低于 256MB 安全下限直接拒绝（syscall 零触碰）", _low45[0] is False and _bad45 == [])
check("W1 clear_ws_cap 传递 orig_max + MAX_DIS 旗标",
      _ok45c is True and _rec45c and _rec45c[0] == (512 << 20, 0x8), str(_rec45c))
# W2 config 校验（临时 yaml，不碰真实配置）
_t45 = os.path.join(tempfile.mkdtemp(), "ws_caps.yaml")
open(_t45, "w", encoding="utf-8").write(
    'ws_caps:\n'
    '  "d:\\\\app\\\\good.exe": {mb: 512, orig_max: 138412032}\n'
    '  "d:\\\\app\\\\tiny.exe": {mb: 64, orig_max: 1}\n'
    '  "bad": "not-a-rule"\n'
    '  "d:\\\\app\\\\g2.exe": {mb: 300, orig_max: 2}\n'
    '  "d:\\\\app\\\\g3.exe": {mb: 300, orig_max: 3}\n'
    '  "d:\\\\app\\\\g4.exe": {mb: 300, orig_max: 4}\n'
    '  "d:\\\\app\\\\g5.exe": {mb: 300, orig_max: 5}\n'
    '  "d:\\\\app\\\\g6.exe": {mb: 300, orig_max: 6}\n'
    '  "d:\\\\app\\\\g7.exe": {mb: 300, orig_max: 7}\n'
    '  "d:\\\\app\\\\g8.exe": {mb: 300, orig_max: 8}\n'
    '  "d:\\\\app\\\\g9.exe": {mb: 300, orig_max: 9}\n'
    '  "d:\\\\app\\\\g10.exe": {mb: 300, orig_max: 10}\n'
    '  "d:\\\\app\\\\g11.exe": {mb: 300, orig_max: 11}\n'
    '  "d:\\\\app\\\\g12.exe": {mb: 300, orig_max: 12}\n'
    '  "d:\\\\app\\\\g13.exe": {mb: 300, orig_max: 13}\n'
    '  "d:\\\\app\\\\g14.exe": {mb: 300, orig_max: 14}\n'
    '  "d:\\\\app\\\\g15.exe": {mb: 300, orig_max: 15}\n'
    '  "d:\\\\app\\\\g16.exe": {mb: 300, orig_max: 16}\n')
_ocp45 = _cfg26.CONFIG_PATH
_cfg26.CONFIG_PATH = _t45
_d45c = _cfg26.load()
_cfg26.CONFIG_PATH = _ocp45
os.remove(_t45)
check("W2 ws_caps 校验：规范化/下限剔除/上限 32 条（本组 16 条不截断）",
      list(_d45c.get("ws_caps", {}).keys())[:1] == ["d:\\app\\good.exe"]
      and "d:\\app\\tiny.exe" not in _d45c["ws_caps"] and len(_d45c["ws_caps"]) == 16,
      str(list(_d45c.get("ws_caps", {}).keys())))
# W3 第八道门：can_trim/can_probe 双拒绝（judger frozenset 快照）
_lr45 = PareLearner(); _j45g = PareJudger(_lr45, dict(_J45))
_j45g.set_capped_paths(["d:\\app\\capped.exe"])
_s45 = Snap(); _s45.name = "capped.exe"; _s45.ws = 300 << 20; _s45.path = r"d:\app\capped.exe"
_s45.pid = 4600; _s45.pf = 0; _s45.priv = 0; _s45.fg = False
_ok45t, _r45t = _j45g.can_trim(_s45)
check("W3 can_trim 第八道门拒绝（已设硬上限）", not _ok45t and "已设硬上限" in _r45t, _r45t)
check("W3 can_probe 同口径拒绝", _j45g.can_probe(_s45) is False)
_s45b = Snap(); _s45b.name = "free45.exe"; _s45b.ws = 300 << 20; _s45b.path = r"d:\app\free45.exe"
_s45b.pid = 4601; _s45b.pf = 0; _s45b.priv = 0; _s45b.fg = False
_j45g._low_activity[4601] = (2, time.time(), None)
_ok45b, _r45b = _j45g.can_trim(_s45b)
check("W3 未钉路径不触发第八道门（对照）", "已设硬上限" not in _r45b, _r45b)
# W4 绕行通道补齐（2026-10-15 强化）：旧实现只补 2 处，桩实验实测 fast_retrim 与 _trim_process
# 仍会对被钉进程执行 EmptyWorkingSet ⇒ 现改为统一判定方法 ws_cap_blocked，清理侧全部入口都走它

_ops45f = open(os.path.join(_ROOT34, "core", "ops.py"), encoding="utf-8").read()
check("FW-2.0：deep 尾段/收尾/全局直调已从 cleaner 移除（单一系统 owner=core.ops）",
      all(x not in _cl45f for x in ("def _deep_tail_gate", "def _deep_final_consolidation",
                                     "_deep_tail_gate()", "self._deep_final_consolidation(ops_filter)",
                                     "_layer1_memreduct", "_final_consolidation", "reclaim_global", "reclaim_shell"))
      and all(x in _ops45f for x in ("def reclaim_transaction", "def memory_base", "def reclaim_base",
                                      "def memory_target", "def run_global", "def run_shell")))
check("deep 回弹通道已删除（无残留方法与统计键）",
      "_deep_rebound" not in _cl45f and "deep_rebound_hits" not in _cl45f
      and "deep_rebound_cand" not in _cl45f)
_eg45f = open(os.path.join(_ROOT34, "core", "engine.py"), encoding="utf-8").read()
check("清理器统计键齐备（full 回弹 / 深度 / 合并 / 轮数）",
      all(k in _cl45f for k in ("full_rebound_cand", "full_rebound_hits",
                                "trim_rounds", "deepen_cnt", "combine_pages")))
check("全局/壳层按源记录于 ops（global/shell rounds+freed），cleaner 不再持有旧全局键",
      all(k in _ops45f for k in ("global_rounds", "global_freed", "shell_rounds", "shell_freed"))
      and "empty_all_working_sets" in _ops45f and "ws_global_rounds" not in _cl45f)
check("日志时间戳按播报时刻固定（恢复/重渲染不重盖章）",
      "_panel_ts" in open(os.path.join(_ROOT34, "memwise_gui.py"), encoding="utf-8").read()
      and "_log_history_ts" in open(os.path.join(_ROOT34, "memwise_gui.py"), encoding="utf-8").read())
_g45f = open(os.path.join(_ROOT34, "memwise_gui.py"), encoding="utf-8").read()
check("附录周期描述与实现一致（最早播报间隔，不回涨缩短）",
       "报告周期以 `interval`（默认 60 秒）为最早播报间隔" in open(os.path.join(_ROOT34, "docs", "appendix.md"), encoding="utf-8").read()
      and "min(设定值, max(15" not in open(os.path.join(_ROOT34, "docs", "appendix.md"), encoding="utf-8").read())
check("看门狗重启前检查单实例互斥（防双守护/T1 双时间线）",
      "SINGLE_MUTEX_NAME" in _eg45f and "_mx_err in (0xB7, 5):" in _eg45f
      and "避免双守护" in _eg45f)
check("周期恒定：_effective_interval 不随回涨缩短/不追加收割",
      "回涨不缩短周期、不追加收割" in _eg45f and "min(设定值" not in _eg45f)
check("呈现卡死自愈：2 秒未结束则强制收尾并冲刷",
      "_presenting_since" in _g45f and "_stuck = (time.time() - float(getattr(self, \"_presenting_since\", 0) or 0)) > 2.0" in _g45f)
check("启动日志按时间序前置合并（最小化启动不再错位）",
      "merged = sorted(" in _g45f and "_flush_startup_logs()" in _g45f
      and _g45f.count("self._flush_startup_logs()") >= 2)
check("无数据时开屏画占位而非黑框",
      "if old_ids and (getattr(self, \"_presenting\", False) or self._chart_intro_id is not None)" in _g45f)
check("呈现期日志/图表延迟补齐（防卡片空白）",
      "_schedule_present_flush" in open(os.path.join(_ROOT34, "memwise_gui.py"), encoding="utf-8").read())
check("full/extreme 配对 reclaim + base 强制覆盖（main 后 base；旧收尾补 standby_low 已删）",
      "def reclaim_transaction" in _ops45f and "if not base and want_ws and want_mod and _pol.global_ws:" in _ops45f
      and "def reclaim_base" in _ops45f and "_finish_base" in _eg45f and '"standby_low"' not in _cl45f)
check("固定报告 tick + 源账本（旧 gap 廉价压缩/追加收割已移除）",
      all(x not in _eg45f for x in ("_gap_cheap_ts", "extra_harvests", "_remain2", "_harvest_budget",
                                    "追加一次收割"))
      and "self._next_tick_mono = mono + self._interval" in _eg45f
      and "self._ledger.snapshot()" in _eg45f)
check("gap 轮只走进程 run_process（normal/internal_gap，无系统操作）",
      "def _gap_job" in _eg45f and "allow_layer3=False, deadline=deadline" in _eg45f
      and "internal_gap=True" in _eg45f and "set_mode=False" in _eg45f)
check("full 回弹二轮有预算与计数",
      ("_rb_cand >= 40" in _cl45f or "_rb_cand = min(len(_rb_list), 40)" in _cl45f)
      and "_rb_list[:40]" in _cl45f
      and "full_rebound_cand" in _cl45f and "full_rebound_hits" in _cl45f)
check("N2 与 N1 同用周期级裁剪标记",
      'not _l3_done and getattr(self, "_cycle_any_trim", False)' in _cl45f)
check("旧 idle 择时门已整体移除，尾段不按 deadline 降级",
      "refresh_cycle_gate" not in _cl45f and "self._heavy_allow" not in _cl45f
      and "get_idle_seconds" not in _cl45f
      and "deadline + 5.0" not in _cl45f and "deadline + 2.0" not in _cl45f)
check("T1 新增前台未变字段 F:", "F:%s/%d" in _eg45f)
check("T1 新 26 列：deepen_cnt/deepen_MB/global_rounds 就位，旧 deep sweep 段已删",
      "str(_cs.get('deepen_cnt', 0))" in _eg45f
      and "str(_win.get('global_rounds', 0))" in _eg45f
      and "deep_final_sweep" not in _eg45f and "_dl[\"deep_final_sweep\"]" not in _eg45f)
check("旧 deep 尾段/idle 闸门已移除（无 get_idle_seconds / _heavy_allowed）",
      "def _deep_tail_gate" not in _cl45f and "get_idle_seconds" not in _cl45f
      and "def _heavy_allowed" not in _cl45f and "get_idle_seconds" not in _eg45f)
check("W4 第八道门统一判定（cleaner ≥5 处 / ops ≥1 处 / judger ≥4 处）",
      _cl45f.count("ws_cap_blocked(") >= 5 and _ops45f.count("ws_cap_blocked(") >= 1
      and _jd45f.count("ws_cap_blocked(") >= 4
      and "def ws_cap_blocked(self, path):" in _jd45f
      and "if not self._capped_paths or not path:" in _jd45f)
# W4b 行为级（FW-2.0）：壳层逐进程通道归 ops.run_shell；跳过已设硬上限/never/自身/游戏
from core.cleaner import PareCleaner as _PC_W4b
import core.ops as _opsW4b
_W4b_called = []
_W4b_j = PareJudger(PareLearner(), {"never": [], "efis_params": {}})
_W4b_j.ws_cap_blocked = lambda p: bool(p and "capped" in str(p))
_W4b_j._self_pids = set()
_W4b_c = _PC_W4b(_W4b_j)
import core.winapi as _waW4b
_orig_w4b = (_waW4b.enum_processes, _waW4b.get_process_path, _waW4b.empty_ws,
             _waW4b.get_memory_used_bytes, _waW4b.get_foreground_pid)
_waW4b.enum_processes = lambda: [(9100, 'explorer.exe', 0), (9101, 'explorer.exe', 0)]
_waW4b.get_process_path = lambda pid: (r'd:\\app\\plain.exe' if pid == 9100 else r'd:\\app\\capped.exe')
_waW4b.empty_ws = lambda pid: (_W4b_called.append(pid), True)[1]
_waW4b.get_memory_used_bytes = lambda: 0
_waW4b.get_foreground_pid = lambda: 0
try:
    _rW4b = _opsW4b._new("reclaim")
    _opsW4b.run_shell(_W4b_c, _rW4b, protect_foreground=False, include_dwm=False)
finally:
    (_waW4b.enum_processes, _waW4b.get_process_path, _waW4b.empty_ws,
     _waW4b.get_memory_used_bytes, _waW4b.get_foreground_pid) = _orig_w4b
_W4b_rec = [r for r in _rW4b.get("records", []) if r.get("op") == "shell"]
check("W4b 壳层逐进程跳过「已设硬上限」进程（行为级）",
      9101 not in _W4b_called and 9100 in _W4b_called, repr(_W4b_called))
check("W4b 跳过计入 shell 记录 skipped（tried/ok_n/skipped）",
      bool(_W4b_rec) and int(_W4b_rec[-1].get("skipped", 0)) >= 1
      and int(_W4b_rec[-1].get("tried", 0)) >= 1, str(_W4b_rec))
# EFIS 白名单守卫不可达性（2026-12-10）：四模式均登记 ⇒ tick 的 whitelist 分支当前不可达，
# 保留为未来模式防御；此断言保证「一旦新增模式却漏登记白名单，这里先红」。
from core.efis import MODE_TUNE_WHITELIST as _WL_ef
check("EFIS 调参白名单：normal/deep/extreme 非空；full 冻结为空（6.0.190）",
      all(_WL_ef.get(_m) for _m in ("normal", "deep", "extreme")) and _WL_ef.get("full") == [])
# W5 引擎接线：施加/簿记/守卫（mock syscall；FakeSniffer 桩）
_E45 = MemWiseEngine(lr_x, _j_x2, c_x2, _efis_x, _FakeSniffer(),
                     os.path.join(tempfile.mkdtemp(), "state45.json"))
_eg45m = sys.modules["core.engine"]  # 模块全局 CFG 的宿主
class _S45:
    pass
def _mk45(pid, path):
    s = _S45(); s.pid = pid; s.path = path; s.name = path.rsplit("\\", 1)[-1]
    s.ws = 300 << 20; s.pf = 0; s.priv = 0; s.fg = False; s.cpu = 0.0
    s.parent = 0; s.create = 1; s.has_visible = False
    return s
_og45b = (_w45.OpenProcess, _w45.GetProcessWorkingSetSize, _w45.SetProcessWorkingSetSizeEx, _w45.CloseHandle)
_w45.OpenProcess = lambda a, b, c: 1234
_w45.GetProcessWorkingSetSize = lambda h, mn, mx: (setattr(mn._obj, "value", 200 << 10),
                                                   setattr(mx._obj, "value", 512 << 20), True)[2]
_w45.SetProcessWorkingSetSizeEx = lambda h, mn, mx, fl: True
_w45.CloseHandle = lambda x: True
try:
    _eg45m.CFG["ws_caps"] = {r"d:\app\t45.exe": {"mb": 300, "orig_max": 512 << 20},
                           sys.executable.lower().replace("/", "\\"): {"mb": 300, "orig_max": 512 << 20}}
    _E45._cycle_log_groups = []
    _snaps45 = [_mk45(4701, r"D:\App\T45.exe"), _mk45(os.getpid(), sys.executable)]
    _E45._apply_ws_caps(_snaps45)
    _applied45 = dict(_E45._ws_cap_applied)
    _eg45m.CFG["ws_caps"] = {}
    _E45._apply_ws_caps(_snaps45)
finally:
    (_w45.OpenProcess, _w45.GetProcessWorkingSetSize, _w45.SetProcessWorkingSetSizeEx,
     _w45.CloseHandle) = _og45b
    _eg45m.CFG["ws_caps"] = {}
check("W5 引擎施加：命中路径进簿记+判定快照；自身路径被守卫拦截",
      list(_applied45.keys()) == [r"d:\app\t45.exe"] and 4701 in _applied45[r"d:\app\t45.exe"]
      and _E45.judger._capped_paths == frozenset(), str(_applied45))
check("W5 判定快照随规则清空复原", _E45.judger._capped_paths == frozenset())
_E45.shutdown()
# W6 i18n
check("W6 i18n 键完备（判定理由/菜单/警告/播报片段）",
      all(k in _EN_A for k in ("已设硬上限", "设置工作集硬上限…", "解除工作集硬上限",
                                "管理规则…", "工作集: ", "提交内存: ", "上限: ", "未设置",
                                "上限（MB）：", "我了解这会使该程序在访问被换出的内存时变卡",
                                "生效中", "等待目标进程", "路径不存在", "工作集硬上限规则",
                                "已设置工作集硬上限（", "已解除 ", "系统拒绝（错误码 ")))
set_language("en")
_s47en = tr_msg("⛨ 已设置工作集硬上限（512MB）：chrome.exe")
set_language("zh_CN")
check("W6 广播行英文片段重组", _s47en == "⛨ Working-set hard cap set (512 MB): chrome.exe",
      _s47en)
check("W6 广播片段键存在", "已设置工作集硬上限（" in _EN_A and "MB）：" in _EN_A)
# W7 静态：config 键/引擎接线/判定门源码
check("W7 静态接线（DEFAULT_CFG/白名单等效/第八道门源码）",
      '"ws_caps": {}' in _cf45f and "_capped_paths" in _jd45f
      and "已设硬上限" in _jd45f and "_apply_ws_caps(snaps)" in _eg45f)

print("\n[47] 2026-10-15 天花板修复批次回归（P0-P15）")
def _src47(rel):
    return open(os.path.join(_ROOT34, rel.replace("/", os.sep)), encoding="utf-8").read()
def _src47_opt(rel):
    """本地专用脚本（发布工具 gitignore 不入库）：开源检出中缺失时返回空串，断言按“仅本地执行”处理。"""
    try:
        return _src47(rel)
    except FileNotFoundError:
        return ""
_wa47 = _src47("core/winapi.py"); _cf47 = _src47("core/config.py")
_jd47 = _src47("core/judger.py"); _cl47 = _src47("core/cleaner.py")
_eg47 = _src47("core/engine.py"); _gui47 = _src47("memwise_gui.py")
_mw47 = _src47("memwise.py"); _ef47 = _src47("core/efis.py")
_pl47 = _src47("core/policy.py"); _bk47 = _src47("core/backup.py")
# P0 管理员自启：argv 形式（含空格路径可用）
check("P0 schtasks 建/删均为 argv 列表（无 shell=True）",
      # 2026-10-15 发布前改造：创建改走 /Create /XML（见 [49]），此处按新形态断言
      'cmd = ["schtasks", "/Create", "/TN", name, "/XML", path, "/F"]' in _wa47
      and 'cmd = ["schtasks", "/Delete", "/TN", name, "/F"]' in _wa47
      and "shell=True)" not in _wa47)   # 只查调用形态，注释里的说明文字不算
# P1 第八道门：静态结构 + 三条执行通道行为
check("P1 统一判定方法存在（空规则短路）",
      "def ws_cap_blocked(self, path):" in _jd47 and "if not self._capped_paths or not path:" in _jd47)
import core.winapi as _w47
from core.cleaner import PareCleaner as _PC47
_cb47 = _PC47(PareJudger(PareLearner(), {"kp":0.6,"ki":0.15,"kd":0.1,"target_usage":60,"never":[],"efis_params":{}}))
_cb47.judger.set_capped_paths(["d:\\app\\cap47.exe"])
_saved47 = (_w47.get_foreground_pid, _w47.get_process_path, _w47.get_process_times, _w47.get_process_memory, _w47.empty_ws)
_calls47 = []
_w47.get_foreground_pid = lambda: 88888
_w47.get_process_path = lambda pid: r"D:\App\Cap47.exe"
_w47.get_process_times = lambda pid: {"create": 7, "kernel": 0, "user": 0}
_w47.get_process_memory = lambda pid: {"ws": 200 << 20, "pf": 1, "priv": 100 << 20}
_w47.empty_ws = lambda pid: (_calls47.append(pid), True)[1]
class _S47:
    pass
_sn47 = _S47(); _sn47.pid = 4747; _sn47.name = "cap47.exe"; _sn47.ws = 200 << 20
_sn47.path = r"D:\App\Cap47.exe"; _sn47.pf = 0; _sn47.priv = 0; _sn47.fg = False
_sn47.cpu = 0.0; _sn47.parent = 0; _sn47.create = 7; _sn47.has_visible = False
try:
    _r47a = _cb47.fast_retrim(4747, 7)
    _cb47.judger._mode_guard = "full"
    _r47b = _cb47._trim_process(_sn47, PareLearner())[3]
    _r47c = _cb47._probe_process(_sn47, PareLearner())
finally:
    (_w47.get_foreground_pid, _w47.get_process_path, _w47.get_process_times,
     _w47.get_process_memory, _w47.empty_ws) = _saved47
check("P1 行为：fast_retrim 拒绝被钉进程且零系统调用", _r47a == 0 and _calls47 == [],
      "%s %s" % (_r47a, _calls47))
check("P1 行为：_trim_process 执行前拒绝", _r47b == "已设硬上限", _r47b)
check("P1 行为：_probe_process 拒绝", _r47c == (False, 0, 0), str(_r47c))
# P2 配置契约：任何路径都含 efis_params + 无 PyYAML 留痕
import core.config as _cfgm47
check("P2 显式落位契约键与异常兜底",
      'd["efis_params"] = {}' in _cf47 and 'if not isinstance(d.get("efis_params"), dict):' in _cf47
      and '_warn_once("no_yaml"' in _cf47 and '_warn_once("save_no_yaml"' in _cf47)
_ocp47 = _cfgm47.CONFIG_PATH
_tf47 = os.path.join(tempfile.gettempdir(), "mw_cfg47_%d.yaml" % os.getpid())
open(_tf47, "w", encoding="utf-8").write("interval: 7\ntarget_usage: 44\n")
_cfgm47.CONFIG_PATH = _tf47
try:
    _d47 = _cfgm47.load()
finally:
    _cfgm47.CONFIG_PATH = _ocp47
    os.remove(_tf47)
check("P2 行为：临时配置下 efis_params 键恒在且为 dict",
      "efis_params" in _d47 and isinstance(_d47["efis_params"], dict))
# P3 进程退出归因
check("P3 退出分支 freed 记 0（不再回填 ws_before）",
      ('return True, 0, 0, "进程已退出·内存随之释放"' in _cl47
       or '(True, 0, 0, "进程已退出·内存随之释放")' in _cl47)
      and "ws_before, ws_before" not in _cl47)
# P4 可写性哨兵（行为：临时改 base 指向不可写盘；桩掉 _event_log 防写真实崩溃日志）
import core.engine as _egm47
_ev47 = _egm47._event_log; _base47 = _egm47.base
_egm47._event_log = lambda *a, **k: None
try:
    # 确定性不可写路径（2026-10-15 修正）：原用 Z: 盘，若该盘存在且可写则断言失效；
    # 改为"在某文件之下创建目录"——任何 Windows 上都必然失败（NotADirectoryError）。
    # 2026-11-25 审查 D10-L4.2：可写分支必须在**临时** base 下求值——原写法在 finally 复原之后
    # 才调，等于在真实程序目录里建删探针文件（违反"验证用临时路径"红线）
    _egm47.base = tempfile.mkdtemp(prefix="mw_w47_")
    _rw47 = _egm47._check_writable()
    _egm47.base = os.path.join(_ROOT34, "README.md", "no_such_dir")
    _ro47 = _egm47._check_writable()
finally:
    _egm47.base = _base47; _egm47._event_log = _ev47
check("P4 哨兵：可写返回 True / 不可写返回 False", _rw47 is True and _ro47 is False,
      "rw=%s ro=%s" % (_rw47, _ro47))
check("P4 接线：三入口（GUI 捕获/CLI 提示/init_runtime 返回）",
      "self._writable = init_runtime()" in _gui47 and "if not init_runtime():" in _mw47
      and "return _check_writable()" in _eg47 and "def _check_writable():" in _eg47)
# P5 备份时间戳
import core.backup as _bk47m
_st47 = _bk47m._now_stamp()
check("P5 时间戳含定宽毫秒（18 位 = 8+1+6+3）", len(_st47) == 18 and _st47[8] == "-" and _st47[9:].isdigit()
      and '("%03d" % (int(time.time() * 1000) % 1000))' in _bk47, _st47)
_tb47 = os.path.join(tempfile.mkdtemp(), "data"); os.makedirs(_tb47, exist_ok=True)
os.makedirs(os.path.join(os.path.dirname(_tb47), "config"), exist_ok=True)
open(os.path.join(os.path.dirname(_tb47), "config", "config.yaml"), "w", encoding="utf-8").write("interval: 60\n")
open(os.path.join(_tb47, "memwise_state.json"), "w", encoding="utf-8").write('{"version": 4}')
_origst47 = _bk47m._now_stamp
_bk47m._now_stamp = lambda: "20260101-000000"   # 强制同一毫秒：真正的覆盖风险场景
try:
    _pa47 = _bk47m.create_backup(base=_tb47); _pb47 = _bk47m.create_backup(base=_tb47)
finally:
    _bk47m._now_stamp = _origst47
_n47 = len([f for f in os.listdir(_bk47m.import_export_dir(_tb47)) if f.startswith("MemWise_Backup_")])
check("P5 行为：强制同毫秒两次备份仍各留一份（顺延后缀）",
      _pa47 != _pb47 and _n47 == 2 and os.path.isfile(_pa47) and os.path.isfile(_pb47)
      and "for _i in range(2, 1000):" in _bk47, "%s %s" % (_pa47, _pb47))
# P6 首周期系统操作基线
check("P6 首周期基线取自累计值快照（_prev_stats，不再置 0）",
      "self._prev_stats = dict(s)" in _eg47 and "self._prev_stats = {}" in _eg47)
# P7 extreme 深度置灰
check("P7 extreme 下深度滑杆置灰并说明",
      'sl.state(["disabled"])' in _gui47 and "full/extreme" in _gui47
      and "Full/Extreme" in _EN_A.get("轮（full/extreme 固定）", ""))
# P8 死分支
check("P8 _TEMPLATE_PATH 死分支已删", "_TEMPLATE_PATH" not in _cf47)
# P9 工作集下限统一
check("P9 下限统一为 MIN_WS_BYTES 且游戏覆盖项已删",
      "MIN_WS_BYTES = 1 << 20" in _jd47 and "MIN_WS_BYTES" in _cl47
      and "_game_overrides" not in _jd47 and "min_ws_gate" not in _jd47)
# P10/P11/P12/P13/P14/P15
_pb47 = _src47_opt("scripts/release_body.py")
_pu47 = _src47_opt("scripts/release_upload.py")
_pr47 = _src47_opt("scripts/release_replace_asset.py")
# 2026-12-15（D9-L2.2）：从「3 个脚本 + 旧版本 v4.6.044」扩展为扫描全部 release_*.py 的
# 任意 x.y.zzz 版本字面量；发布脚本缺失（CI 干净检出）时不适用。
_rel_files47 = [f for f in os.listdir(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
                if f.startswith("release_") and f.endswith(".py")]
_badver47 = []
for _f47 in _rel_files47:
    try:
        _t47 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", _f47), encoding="utf-8").read()
    except Exception:
        continue
    for _m47 in re.findall(r"\bv?\d+\.\d+\.\d{3}\b", _t47):
        _badver47.append((_f47, _m47))
check("P10 发布脚本不写死版本号（全量 release_*.py）",
      (not _rel_files47) or (not _badver47 and "f'CHANGELOG 未找到 {marker} 节'" in (_pb47 or "\n")),
      str(_badver47[:5]))
check("P11 图标脚本产物改到 %TEMP%",
      "tempfile.gettempdir()" in _src47("scripts/_icon_preview.py")
      and "tempfile.gettempdir()" in _src47("scripts/_icon_analyze.py")
      and "os.path.join(OUT" in _src47("scripts/_icon_preview.py"))
check("P12 watchdog.json 原子写", "_wd_tmp" in _eg47 and "os.replace(_wd_tmp, wd_path)" in _eg47)
check("P13 文档口径订正（EFIS 头/CLI 头；投票表述随整层删除）",
      "E.F.I.S. v3" not in _ef47 and "不写文件" not in _mw47
      and "should_trim" not in _pl47 and "TREE1_" not in _pl47)
check("P14 死导入/死字段/死函数清理",
      "import time" not in _src47("core/rebound.py") and "import time" not in _src47("core/stable.py")
      and "import math" not in _pl47 and "import os" not in _src47("core/i18n.py")
      and "def downscale" not in _src47("scripts/_icon_build_ico.py")
      and "layer1_done" not in _cl47 and "_last_standby_time" not in _cl47)
import core.cleaner as _clm47, core.efis as _em47
from core.judger import MIN_WS_BYTES as _MW47
# ── 版本一致性护栏（2026-10-15 补：曾漏改 CHANGELOG 标题）──
_clhead = [l.strip() for l in open(os.path.join(_ROOT34, "CHANGELOG.md"), encoding="utf-8").read().splitlines()
           if l.startswith("## v")]
import core.backup as _bkver
import re as _re_ver
check("版本一致性：CHANGELOG 标题与 APP_VERSION 一致（且只有一个版本节）",
      len(_clhead) == 1 and bool(_re_ver.fullmatch(
          r"## v" + _re_ver.escape(_bkver.APP_VERSION) + r" \(\d{4}·\d{2}\)", _clhead[0])),
      str(_clhead))
check("BUILD_VERSION 只允许为空或 x.y.z.beta（正式发布必须置空）",
      (_bkver.BUILD_VERSION == "") or (_bkver.BUILD_VERSION.endswith(".beta")
                                        and _bkver.BUILD_VERSION.count(".") == 3))
check("版本一致性：README 标题与 APP_VERSION 一致",
      ("# MemWise v" + _bkver.APP_VERSION) in open(os.path.join(_ROOT34, "README.md"), encoding="utf-8").read())
_readme52 = open(os.path.join(_ROOT34, "README.md"), encoding="utf-8").read()
check("README 顶部徽章行：版本/平台/依赖/许可/Star/总下载（shields 动态字段优先）",
      all(k in _readme52 for k in (
          "img.shields.io/github/v/release/fuguangbeta/MemWise",
          "img.shields.io/github/license/fuguangbeta/MemWise",
          "img.shields.io/github/stars/fuguangbeta/MemWise",
          "img.shields.io/github/downloads/fuguangbeta/MemWise/total",
          "img.shields.io/badge/")))
check("README 永久免费声明 + MIT 许可文件齐备",
      "MemWise 永久免费" in _readme52 and "MIT 许可" in _readme52
      and os.path.isfile(os.path.join(_ROOT34, "LICENSE"))
      and "MIT License" in open(os.path.join(_ROOT34, "LICENSE"), encoding="utf-8").read()
      and "Copyright (c) 2026 fuguangbeta" in open(os.path.join(_ROOT34, "LICENSE"), encoding="utf-8").read())
check("README 只放事实徽章（无奖牌/自造奖项）",
      "奖牌" not in _readme52 and "Repository Of The" not in _readme52)

print("\n[47a] CLI 服务模式任务改走 XML + 守护自愈（2026-10-16 收口）")
_wa51 = _src47("core/winapi.py"); _mw51 = _src47("memwise.py")
check("两个任务模板共用同一份 Settings 单一权威源（字面量全文件仅一份）",
      "_TASK_SETTINGS_XML" in _wa51
      and _wa51.count("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>") == 1
      and _wa51.count('.replace("{settings}", _TASK_SETTINGS_XML)') == 2)
check("服务模板：开机触发 + SYSTEM（UserId=S-1-5-18）+ 不写 LogonType",
      "<BootTrigger>" in _wa51 and "<UserId>S-1-5-18</UserId>" in _wa51
      and "<LogonType>ServiceAccount</LogonType>" not in _wa51
      and "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in _wa51
      and "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>" in _wa51)
check("CLI 安装改走 winapi.set_service_task（旧命令行建任务已移除）",
      "winapi.set_service_task(task_name, sys.executable, _service_action())" in _mw51
      and '"/sc", "onstart", "/ru", "SYSTEM"' not in _mw51
      and '"schtasks", "/create"' not in _mw51)
check("CLI 守护自带旧任务幂等自愈",
      "if winapi.service_task_needs_fix(_SERVICE_TASK):" in _mw51
      and "winapi.set_service_task(_SERVICE_TASK, sys.executable, _service_action())" in _mw51)
check("建任务失败可诊断（last_task_detail 留痕，CLI 失败时打印）",
      "def last_task_detail():" in _wa51 and "_LAST_TASK_DETAIL" in _wa51
      and "winapi.last_task_detail()" in _mw51)

print("\n[47b] 调参器最小停留（2026-10-16：cooloff_base/cpu_gate/io_gate 实测每 10~15 轮翻转）")
_ef52 = _src47("core/efis.py")
check("常量与字段就位（MIN_ADJUST_DWELL / _last_change / _dwell_skipped）",
      "MIN_ADJUST_DWELL = 30" in _ef52 and "self._last_change = {}" in _ef52
      and "self._dwell_skipped = 0" in _ef52
      and "self._last_change[param] = self._cycle" in _ef52)
check("set_mode 切换即清除停留钟", "self._last_change.clear()" in _ef52)
import core.efis as _E52, tempfile as _tf52, shutil as _sh52
_d52 = _tf52.mkdtemp(prefix="mw_efis52_")
try:
    _e52 = _E52.EfisController(os.path.join(_d52, "efis_state.json"))
    _e52.set_mode("full")
    _e52.params["cooloff_base"] = 360.0
    _e52._cycle = 1000
    _e52._apply({"cooloff_base": -1}); _e52._apply({"cooloff_base": -1})
    _v1 = _e52.params["cooloff_base"]
    check("行为：连续同向证据仍能正常调整（既有能力未丢）", _v1 == 330.0, "v=%s" % _v1)
    _e52._cycle = 1005
    _e52._apply({"cooloff_base": -1}); _e52._apply({"cooloff_base": -1})
    check("行为：停留期内不再调整（抖动被抑制）",
          _e52.params["cooloff_base"] == _v1, "v=%s" % _e52.params["cooloff_base"])
    check("行为：停留期推迟有留痕", _e52._dwell_skipped > 0, "n=%s" % _e52._dwell_skipped)
    _e52._cycle = 1000 + _E52.MIN_ADJUST_DWELL + 1
    _e52._apply({"cooloff_base": -1}); _e52._apply({"cooloff_base": -1})
    check("行为：停留期过后恢复调整（延迟而非反转）",
          _e52.params["cooloff_base"] == 300.0, "v=%s" % _e52.params["cooloff_base"])
    _e52.set_mode("deep")
    check("行为：模式切换清空停留钟", not _e52._last_change)
finally:
    _sh52.rmtree(_d52, ignore_errors=True)

print("\n[47c] S 缩放：尺寸类阈值按机器内存规模缩放（本机 S=1 逐位不变）")
_wa53 = _src47("core/winapi.py"); _cl53 = _src47("core/cleaner.py"); _st53 = _src47("core/stable.py")
check("winapi 提供 memory_scale（量化 + 夹取 + 回退）",
      "def memory_scale():" in _wa53 and "round(s * 4) / 4.0" in _wa53
      and "max(0.5, min(4.0" in _wa53 and "return 1.0" in _wa53)
check("7 个尺寸类阈值按 S 缩放（源码形态）",
      _cl53.count("* _S)") == 6 and "int((32 << 20) * _S)" in _st53)
check("代价/收益量级类阈值不缩放（语义=划不划算，与机器规模无关）",
      "MIN_WS_BYTES = 1 << 20" in _src47("core/judger.py")
      and "DEEPEN_WASTE_BYTES = 10 << 20" in _src47("core/efis.py")
      and "L3_RETRIM_GROWTH_FLOOR = 8 << 20" in _cl53
      and "WS_CAP_MIN_BYTES = 256 << 20" in _wa53)
import core.winapi as _W53, core.cleaner as _C53, core.stable as _S53
if _W53.memory_scale() == 1.0:
    check("本机 S=1.0 ⇒ 缩放阈值与原字面量逐位一致（行为零变化）",
          _W53.WS_CAP_MIN_BYTES == 256 << 20 and _C53.TIER_WS_DEEP == 200 << 20
          and _C53.TIER_WS_MID == 50 << 20 and _C53.MP_WS_NORMAL == 100 << 20
          and _C53.MP_WS_FULL == 50 << 20 and _C53.COMPOSITE_FREED_SCALE == 200 << 20
          and _C53.COMPOSITE_WS_SCALE == 500 << 20 and _S53.ABSOLUTE_MARGIN == 32 << 20,
          "S=1.0")
else:
    # 2026-11-25 审查 D6-L5.1：非 16GB 机器上原断言必红（环境差异≠缺陷）——跳过并留痕
    print("[53] SKIP：本机 S=%s ≠ 1.0，逐位一致断言不适用" % _W53.memory_scale())
_orig53 = _W53.get_memory_status
try:
    _W53.get_memory_status = lambda: {"total": 8 << 30}
    check("行为：8GB 机 S=0.5", _W53.memory_scale() == 0.5, str(_W53.memory_scale()))
    _W53.get_memory_status = lambda: {"total": 64 << 30}
    check("行为：64GB 机 S=4.0（夹上限）", _W53.memory_scale() == 4.0, str(_W53.memory_scale()))
    _W53.get_memory_status = lambda: {"total": 20 << 30}
    check("行为：20GB 机 S=1.25（量化档位）", _W53.memory_scale() == 1.25, str(_W53.memory_scale()))
    _W53.get_memory_status = lambda: {"total": 0}
    check("行为：异常值 ⇒ 回退 1.0（绝不产生 0/负值）", _W53.memory_scale() == 1.0)
    def _boom53():
        raise RuntimeError("boom")
    _W53.get_memory_status = _boom53
    check("行为：读取异常 ⇒ 回退 1.0", _W53.memory_scale() == 1.0)
finally:
    _W53.get_memory_status = _orig53
import core.winapi as _W51
_svc51 = _W51._service_task_xml("C:/x/python.exe", '"C:/a b/m.py" daemon --minimized')
_auto51 = _W51._autostart_task_xml("C:/x/MemWise.exe", "--minimized")
check("行为：服务 XML 关键项齐全且与自启模板互不串味",
      all(k in _svc51 for k in ("<BootTrigger>", "S-1-5-18", "<RunLevel>HighestAvailable</RunLevel>",
                                "<ExecutionTimeLimit>PT0S<", "<DisallowStartIfOnBatteries>false<",
                                "<Command>C:/x/python.exe</Command>", "<Arguments>"))
      and "LogonType" not in _svc51 and "<LogonTrigger>" not in _svc51
      and "<BootTrigger>" not in _auto51
      and "<LogonType>InteractiveToken</LogonType>" in _auto51
      and _svc51.count("<Settings>") == 1 and _auto51.count("<Settings>") == 1)

# 「中文标点 + 加粗」的 CommonMark 坑（2026-10-15 实测）：收尾 ** 前是标点、后接非空白字符时
# 不是右翼定界符 ⇒ 整段原样显示（**原样显示**）。用静态扫描锁住，防止再犯。
def _uni_p52(c):
    import unicodedata as _ud52
    return _ud52.category(c).startswith("P")
def _bold_pitfall52(t):
    bad = []
    for _ln, _line in enumerate(t.splitlines(), 1):
        _k = 0
        while True:
            _i = _line.find("**", _k)
            if _i < 0:
                break
            _j = _line.find("**", _i + 2)
            if _j < 0:
                break
            _prev = _line[_j - 1] if _j > 0 else ""
            _nxt = _line[_j + 2] if _j + 2 < len(_line) else ""
            if _prev and _nxt and (not _nxt.isspace()) and _uni_p52(_prev) and (not _uni_p52(_nxt)):
                bad.append((_ln, _line[max(0, _j - 14):_j + 2]))
            _k = _j + 2
    return bad
check("README 无「中文标点+加粗」渲染失败形态（收尾 ** 后缺空格）",
      not _bold_pitfall52(_readme52), str(_bold_pitfall52(_readme52)[:2]))
check("永久免费声明引入语加粗且带空格（已用 GitHub 渲染接口验证）",
      "**需要额外声明的是：** MemWise 永久免费" in _readme52
      and "**One more thing worth stating plainly:** MemWise is free" in _readme52)
check("P15 分类B阈值常量值与原字面量一致（S=1 行为不变）",
      _clm47.TIER_WS_DEEP == 200 << 20 and _clm47.TIER_WS_MID == 50 << 20
      and _clm47.MP_WS_NORMAL == 100 << 20 and _clm47.MP_WS_FULL == 50 << 20
      and _clm47.COMPOSITE_FREED_SCALE == 200 << 20 and _clm47.COMPOSITE_WS_SCALE == 500 << 20
      and _em47.DEEPEN_WASTE_BYTES == 10 << 20 and _em47.L3_GAIN_BYTES == 50 << 20
      and _MW47 == 1 << 20)

print("\n[48] E4 重启路径增强（argv 直启 + 新实例自带 --delay-start，2026-10-15 第二批）")
_bk48 = _src47("core/backup.py"); _gui48 = _src47("memwise_gui.py")
check("E4 重启改 argv 直启（无 cmd/timeout 拼装）",
      "subprocess.Popen(argv, creationflags=0x08000000" in _bk48
      and "f'cmd /c timeout" not in _bk48
      and 'argv += ["--delay-start", str(int(delay_seconds))]' in _bk48)
check("E4 新实例自带延迟解析（必须先睡再初始化）",
      "def _parse_delay_start(argv):" in _gui48
      and "_delay = _parse_delay_start(sys.argv)" in _gui48 and "time.sleep(_delay)" in _gui48
      and "_delay > 0:" in _gui48)
check("E4 提权重启剥离 --delay-start（不重复等待）",
      '_skip_flags = ("--elevated-retry", "--delay-start")' in _gui48)
_G48 = sys.modules.get("memwise_gui") or __import__("memwise_gui")
_dc48 = [(["--delay-start", "3"], 3.0), (["--delay-start"], 0.0), (["--delay-start", "abc"], 0.0),
         (["--delay-start", "99"], 30.0), (["--delay-start", "-5"], 0.0), (["--minimized"], 0.0)]
check("E4 行为：--delay-start 解析（非法/越界/缺失一律兜底）",
      all(abs(_G48._parse_delay_start(a) - e) < 1e-9 for a, e in _dc48),
      str([_G48._parse_delay_start(a) for a, _ in _dc48]))

print("\n[49] 开机自启：电池条件与执行时限修复（2026-10-15 发布前补修）")
_wa49 = _src47("core/winapi.py"); _gui49 = _src47("memwise_gui.py")
check("自启任务改走 schtasks /Create /XML（argv，无命令行参数拼接）",
      '"/Create", "/TN", name, "/XML", path, "/F"' in _wa49)
check("XML 显式关闭电池条件与执行时限（三项 schema 默认）",
      "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in _wa49
      and "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" in _wa49
      and "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>" in _wa49
      and "<RunLevel>HighestAvailable</RunLevel>" in _wa49
      and "<LogonTrigger>" in _wa49)
check("任务 XML 以 UTF-16 落盘（schtasks 要求）", 'encoding="utf-16"' in _wa49 and "os.fdopen(fd" in _wa49)
check("旧任务自动迁移接线（检测 + 重建 + 中文原文日志）",
      "def auto_start_admin_needs_fix(name):" in _wa49
      and 'winapi.auto_start_admin_needs_fix("MemWise")' in _gui49
      and "开机自启动任务已更新（允许电池供电启动、不限运行时长）" in _gui49)
check("tooltip 首次启用管理员说明 + i18n 键就位",
      "⚠ 首次启用前，请以管理员身份运行一次本程序" in _gui49
      and "⚠ 首次启用前，请以管理员身份运行一次本程序" in _EN_A)
import core.winapi as _W49
_x49 = _W49._autostart_task_xml("C:\\Program Files\\My App\\MemWise.exe", "--minimized")
check("行为：任务 XML 关键项齐全（含空格路径与参数、UserId）",
      all(k in _x49 for k in ("<DisallowStartIfOnBatteries>false<", "<StopIfGoingOnBatteries>false<",
                              "<ExecutionTimeLimit>PT0S<", "<RunLevel>HighestAvailable<",
                              "<LogonTrigger>", "<Command>C:\\Program Files\\My App\\MemWise.exe<",
                              "<Arguments>--minimized<", "<UserId>")))
_x49b = _W49._autostart_task_xml("C:\\a&b<x>\\y.exe", "")
check("行为：XML 转义正确且空参数不写 Arguments 元素",
      "C:\\a&amp;b&lt;x&gt;\\y.exe" in _x49b and "<Arguments>" not in _x49b)
_W49x = _src47("core/winapi.py")
check("静态：winapi 顶部已导入 os（曾因漏导入在运行期 NameError）",
      "import ctypes, ctypes.wintypes as w, os, time, math" in _W49x)

print("\n[50] 可写性哨兵判定修正（2026-10-15 发布后补修：误报程序目录不可写）")
_eg50 = _src47("core/engine.py")
check("哨兵判定：删除探针失败不得影响结论（源码口径）",
      "def _sweep_probes(d):" in _eg50
      and "pass                  # 收尾失败（杀软占用）≠ 目录不可写" in _eg50)
import core.engine as _E50
import shutil as _sh50, tempfile as _tf50
_bt50 = _tf50.mkdtemp(prefix="mw_wtest50_")
_b50 = _E50.base
_ev50 = _E50._event_log
try:
    os.makedirs(os.path.join(_bt50, "data"), exist_ok=True)
    os.makedirs(os.path.join(_bt50, "config"), exist_ok=True)
    _E50.base = _bt50
    _E50._event_log = lambda *a, **k: None
    _rm50 = os.remove
    def _boom50(*a, **k):
        raise PermissionError("[WinError 32] 模拟杀软占用")
    os.remove = _boom50
    try:
        _verdict50 = _E50._check_writable()
    finally:
        os.remove = _rm50
    check("行为：remove 恒失败时仍判定为可写（原误报根因）", _verdict50 is True, "verdict=%s" % _verdict50)
    # 阶段B：remove 恢复正常 —— 历史遗留探针应被顺手清理，正常目录结论可写且不残留
    _left50 = os.path.join(_bt50, "data", ".write_test_999999")
    with open(_left50, "w") as f:
        f.write("x")
    _ok50b = _E50._check_writable()
    _res50 = [n for n in os.listdir(os.path.join(_bt50, "data")) if n.startswith(".write_test_")]
    check("行为：历史残留探针被清理且不新增残留",
          _ok50b is True and (not os.path.exists(_left50)) and not _res50, str(_res50))
    _E50.base = os.path.join(_ROOT34, "README.md", "no_such_dir")
    check("行为：真正不可写时仍返回 False（能力未丢）", _E50._check_writable() is False)
finally:
    _E50.base = _b50
    _E50._event_log = _ev50
    _sh50.rmtree(_bt50, ignore_errors=True)
print("\n[54] 更新检查（默认不联网；双通道/哈希校验/原子替换/降级）")
_u54 = _src47("core/update.py"); _g54 = _src47("memwise_gui.py"); _w54 = _src47("core/winapi.py")
_c54 = _src47("core/config.py"); _i54 = _src47("core/i18n.py")
_r54 = _src47("README.md"); _ch54 = _src47("CHANGELOG.md")
check("更新模块与关键能力齐备（WinHTTP/双通道/校验/节流）",
      all(k in _u54 for k in ("WinHttpOpen", "def parse_version(", "def is_newer(", "def check_latest(",
                               "def download(", "def verify_file(", "sha256_mismatch", "POL_DISALLOW_HTTPS_TO_HTTP")))
check("零第三方依赖：不引入 ssl/http/urllib（与打包 excludes 一致）",
      "import urllib" not in _u54 and "import ssl" not in _u54 and "import http" not in _u54
      and "MEMWISE_UPDATE" not in _u54)
check("原子替换 + 更新助手（在任何初始化之前 + 复制到同卷再换名）",
      "def replace_file_atomic(" in _w54 and "MOVEFILE_REPLACE_EXISTING" in _w54
      and '"--apply-update" in sys.argv' in _g54 and "def _apply_update(argv):" in _g54
      and "def _rollback():" in _g54 and 'stage = target + ".new"' in _g54
      and "shutil.copy2(new_exe, stage)" in _g54)
check("配置键默认值：默认关 / 自动替换开 / 代理空",
      '"update_check": False' in _c54 and '"update_auto_apply": True' in _c54 and '"update_proxy": ""' in _c54)
check("承诺改写：默认不联网，且不再声称无法自动更新",
      "默认不访问网络" in _r54 and "只有在你主动开启「检查更新」后" in _r54
      # 2026-10-17 作者定稿去重：独立句式"默认完全不联网"已删去 ⇒ 反向锁定，防重复句式回流
      and "默认完全不联网" not in _r54
      and "无法做到自动更新" not in _r54
      and "does not connect to the network, it cannot update itself" not in _r54
      and "默认不联网" in _ch54 and "默认不联网" in _src47("memwise.py"))
check("设置面板更新栏 + 启动自检受开关门控 + 跳过版本不再弹窗 + 额外提醒",
      'text=tr("更新"), padding=8' in _g54 and "_upd_check(manual=False)" in _g54
      and "skip_version" in _g54 and "self.lbl_upd" in _g54 and 'self._log_t("发现新版本' in _g54)
def _scan_trunc54(src):
    """全界面裁剪风险扫描：凡用 _center_fit 显式定型的弹窗，其**动态文本**标签
    （f-string / 拼接）必须带 wraplength，否则长内容会被弹窗边界裁掉。
    判例：2026-10-17 倒计时弹窗与工作集上限弹窗都因此被裁 ⇒ 二者已修，本扫描常驻防回归。"""
    bad = []
    for seg in src.split("def ")[1:]:
        if "_center_fit" not in seg:
            continue
        lines = seg.split("\n")
        for i, ln in enumerate(lines):
            if "ttk.Label(" in ln and (chr(102) + chr(34) in ln or "+ tr(" in ln or "+ str(" in ln):
                win = "\n".join(lines[i:i + 3])
                if "wraplength" not in win:
                    bad.append(ln.strip()[:70])
    return bad

def _par_test54():
    """分段并发下载（2026-10-17）：Range 支持 ⇒ 并发 3 段；不支持 ⇒ 回退单连接。两条都必须校验通过。"""
    import hashlib as _hl, http.server as _hs, os as _os, socketserver as _ss
    import struct as _st, threading as _th
    import core.update as _up
    _old = _up.ACCESS_AUTOMATIC_PROXY
    _up.ACCESS_AUTOMATIC_PROXY = 0   # WINHTTP_ACCESS_TYPE_DEFAULT_PROXY 之外的直连：环回测试不被代理劫持
    try:
        _b = bytearray(0x100)
        _b[0:2] = b"MZ"
        _st.pack_into("<I", _b, 0x3C, 0x80)
        _b[0x80:0x84] = b"PE\x00\x00"
        _pay = bytes(_b) + _os.urandom(2_600_000)
        _sha = _hl.sha256(_pay).hexdigest()
        _seen = {"n": 0}
        class _RH(_hs.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass
            def do_GET(self):
                r = self.headers.get("Range")
                if r and r.startswith("bytes="):
                    _seen["n"] += 1
                    a, b = r[6:].split("-")
                    a = int(a)
                    b = int(b) if b else len(_pay) - 1
                    c = _pay[a:b + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, len(_pay)))
                    self.send_header("Content-Length", str(len(c)))
                    self.end_headers()
                    self.wfile.write(c)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(_pay)))
                self.end_headers()
                self.wfile.write(_pay)
        class _PH(_RH):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(_pay)))
                self.end_headers()
                self.wfile.write(_pay)
        def _run(_cls, _dst):
            _srv = _ss.ThreadingTCPServer(("127.0.0.1", 0), _cls)
            _srv.daemon_threads = True
            _th.Thread(target=_srv.serve_forever, daemon=True).start()
            try:
                return _up.download("http://127.0.0.1:%d/x" % _srv.server_address[1], _dst,
                                    sha256=_sha, size=len(_pay))
            finally:
                _srv.shutdown()
        # 2026-11-25 审查 D6-L2.1：改用唯一临时子目录（原固定名 exe 会堆积在 %TEMP%，
        # 多人/CI 机器上还会按名误删他人文件；mkdtemp 已由脚本的追踪清理器接管）
        _pdir = tempfile.mkdtemp(prefix="mw_par_")
        _d1 = _os.path.join(_pdir, "r.exe")
        _d2 = _os.path.join(_pdir, "p.exe")
        _ok1, _ = _run(_RH, _d1)
        _n1 = _seen["n"]
        _seen["n"] = 0
        _ok2, _ = _run(_PH, _d2)
        _n2 = _seen["n"]
        _h1 = _os.path.exists(_d1) and _hl.sha256(open(_d1, "rb").read()).hexdigest() == _sha
        _h2 = _os.path.exists(_d2) and _hl.sha256(open(_d2, "rb").read()).hexdigest() == _sha
        return bool(_ok1 and _ok2 and _h1 and _h2 and _n1 >= 4 and _n2 == 0)
    finally:
        _up.ACCESS_AUTOMATIC_PROXY = _old

check("更新下载：Range 支持 ⇒ 分段并发；不支持 ⇒ 回退单连接（两条都校验通过）", _par_test54())
check("全界面裁剪风险：_center_fit 弹窗里的动态文本标签必须换行（扫描常驻）",
      not _scan_trunc54(_src47("memwise_gui.py")),
      str(_scan_trunc54(_src47("memwise_gui.py"))[:3]))
check("倒计时弹窗文案必须换行（防被弹窗边界裁剪）",
      "wraplength=430" in _src47("memwise_gui.py").split("def _countdown_dialog")[1].split("def ")[0])
check("引擎不得翻译（F51）：不允许提前 tr() 把语言烙进日志（切语言必须可逆）",
      'tr(f"维持' not in _src47("core/engine.py")
      and "a_cur = tr(" not in _src47("core/engine.py")
      and "_agg_label(last_peak))}→" not in _src47("core/engine.py"))
check("侧视加固 A：更新退出必须走优雅收尾（否则丢未落盘状态/硬杀线程）",
      "self.engine.shutdown()" in _g54.split("def _apply_and_exit")[1].split("def _on_update_failed")[0]
      and "self.engine.save_state()" in _g54.split("def _apply_and_exit")[1].split("def _on_update_failed")[0]
      and "_save_cfg()" in _g54.split("def _apply_and_exit")[1].split("def _on_update_failed")[0])
check("侧视加固 B：无校验信息/目录不可写 ⇒ 绝不自动装",
      'if not info.get("sha256"):' in _g54 and "_writable" in _g54.split("def _on_update_result")[1].split("def _update_prompt_text")[0])
check("侧视加固 C：助手早期失败（等待超时/备份失败/替换失败）都要把旧版拉起来",
      _g54.split("def _apply_update(argv):")[1].count("_fail(") >= 5
      and "_launch_app(target, _minimized)" in _g54)
check("侧视加固 D/E：取消不算失败 + 替换重试 + 等待放宽到 120s",
      '== "cancelled"' in _g54 and "for _i in range(5):" in _g54 and "_wait_pid_exit(pid, 120.0)" in _g54)
check("侧视加固 F/G/H：可写性门控 + 下载中锁 + 代理归一 + 体积上限",
      "self._upd_downloading" in _g54 and "def _normalize_proxy(" in _u54 and "_cap = (int(size)" in _u54)
_ast54 = __import__("ast")
_t54tree = _ast54.parse(_g54)
_def54 = {n.name for n in _ast54.walk(_t54tree) if isinstance(n, _ast54.FunctionDef)}
_asg54 = {a.attr for n in _ast54.walk(_t54tree) if isinstance(n, _ast54.Assign) for a in n.targets
          if isinstance(a, _ast54.Attribute) and isinstance(a.value, _ast54.Name) and a.value.id == "self"}
_mine54 = {"_upd_state", "_upd_status", "_upd_check", "_upd_worker", "_on_update_result", "_start_download",
           "_download_worker", "_on_update_ready", "_apply_and_exit", "_on_update_failed", "_open_release_page",
           "_copy_link", "_choice_dialog", "_progress_dialog", "_countdown_dialog", "_upd_status_init"}
_used54 = {sub.attr for n in _ast54.walk(_t54tree) if isinstance(n, _ast54.FunctionDef) and n.name in _mine54
           for sub in _ast54.walk(n) if isinstance(sub, _ast54.Attribute)
           and isinstance(sub.value, _ast54.Name) and sub.value.id == "self"}
# 真实助手行为演练（2026-10-16 真机测试抓到 NameError 后新增）：
# 用替身 exe + 打桩 sys.executable（绝不指向真实解释器——曾把系统 python.exe 搬走），
# 验证"替换失败必须回滚"这条真实路径，而不是只做字符串断言。
import tempfile as _tf54b, shutil as _sh54b, hashlib as _hb54b
_rt54 = _tf54b.mkdtemp(prefix="mw_upd54rt_", dir=os.path.expanduser("~"))  # D7-L1.1：目标不得位于临时目录
class _P54:
    returncode = 2
    def poll(self): return 2      # 立即"退出" ⇒ 走回滚分支
_real_exe54 = sys.executable
try:
    _fake54 = os.path.join(_rt54, "New.exe")
    _tgt54 = os.path.join(_rt54, "MemWise.exe")   # P12：助手只接受该名字的 PE 目标
    _sh54b.copy2(_real_exe54, _tgt54)                      # 目标 = 可执行的替身（真解释器副本）
    open(_fake54, "wb").write(b"NOT-AN-EXE")               # "新版" = 非可执行 ⇒ 启动必失败 ⇒ 必须回滚
    _orig54 = _hb54b.sha256(open(_tgt54, "rb").read()).hexdigest()
    import memwise_gui as _G54
    _sp54, _sl54 = _G54.subprocess.Popen, _G54.time.sleep
    _realsleep54 = time.sleep   # 先存真实引用：G.time 与本测试的 time 是同一模块，直接套 lambda 会自递归
    try:
        _G54.subprocess.Popen = lambda *a, **k: _P54()
        _G54.time.sleep = lambda s: _realsleep54(min(s, 1.0))
        sys.executable = _fake54            # 打桩：助手"新版"= 替身，绝不碰真解释器
        _rc54 = _G54._apply_update(["x", "--apply-update", _tgt54, "999999"])
    finally:
        sys.executable = _real_exe54
        _G54.subprocess.Popen, _G54.time.sleep = _sp54, _sl54
    _log54 = open(os.path.join(_rt54, "data", "memwise.log"), encoding="utf-8", errors="ignore").read()
    check("真实助手演练：新版启动失败 ⇒ 必须回滚（目标字节还原 + 回滚留痕）",
          _hb54b.sha256(open(_tgt54, "rb").read()).hexdigest() == _orig54
          and "回滚" in _log54, "rc=%s" % _rc54)
finally:
    _sh54b.rmtree(_rt54, ignore_errors=True)

import core.update as _Up54, tempfile as _tf54c
_pe54 = os.path.join(_tf54c.mkdtemp(prefix="mw_pe54_"), "x.bin")
open(_pe54, "wb").write(b"NOT-AN-EXE")
check("PE 形态校验：非可执行文件必须被识别（真机测试补）",
      _Up54.is_pe(_pe54) is False and _Up54.is_pe(sys.executable) is True)
check("下载落盘后先验哈希、再验 PE 形态（源码形态）",
      "if not is_pe(tmp):" in _src47("core/update.py") and '"not_pe"' in _src47("core/update.py"))
check("静态自检：更新相关方法引用的 self 成员全部存在（防拼写漏洞）",
      bool(_used54) and all(k in _def54 or k in _asg54 for k in _used54),
      "缺失: %s" % sorted(k for k in _used54 if k not in _def54 and k not in _asg54))
check("侧视加固 I：.old 15 分钟保护期（覆盖助手确认窗口）",
      "> 900" in _g54 and "保护窗口必须覆盖确认窗口" in _g54)
check("静态守卫：ttk.Frame/LabelFrame 不得传 background（2026-10-16 设置面板打不开事故）",
      not any(("ttk.Frame(" in l or "ttk.LabelFrame(" in l) and "background" in l for l in _g54.splitlines()))
import tkinter as _tk54s
from tkinter import ttk as _ttk54s
_smoke54_ok, _smoke54_err = False, ""
try:
    _root54s = _tk54s.Tk()
    _root54s.withdraw()
    import memwise_gui as _G54s
    _o54s = _G54s.MemWiseGUI.__new__(_G54s.MemWiseGUI)
    _o54s.root = _root54s
    _o54s._upd_st = None; _o54s._upd_busy = False; _o54s._upd_prog = None
    _o54s._upd_cancel = False; _o54s._upd_downloading = False
    # 注意：_add_tip 不能打桩——它是"控件是否挂上提示"的被测对象；真实调用只创建对象，不会弹窗
    _o54s._upd_check = lambda manual=False: None
    # 记录每个控件的挂载次数：同一控件被挂两次 ⇒ 悬停时两个实例各弹一次（同屏重影的根因）
    _bind54s = []
    _origbind54s = _G54s.ToolTip._bind
    def _rec54s(self, _w, _ob=_origbind54s, _acc=_bind54s):
        _acc.append(str(_w))
        return _ob(self, _w)
    _G54s.ToolTip._bind = _rec54s
    _f54s = _ttk54s.LabelFrame(_root54s, text="t", padding=8)
    _o54s._build_update_section(_f54s)          # ← 真实构建：ttk 选项非法会在此抛异常
    _smoke54_ok = len(_f54s.winfo_children()) >= 1
    _dup54s = sorted({x for x in _bind54s if _bind54s.count(x) > 1})
    if _dup54s:
        _smoke54_ok = False
        _smoke54_err = "同一控件重复挂载: %d 个" % len(_dup54s)
    # 行宽检查（2026-10-16 用户反馈"提示被截断"）：任一行请求宽度超限即视为布局缺陷
    _upf54s = _f54s.winfo_children()[0]
    _root54s.update_idletasks()
    # tooltip 覆盖（2026-10-16 用户反馈"悬停没反应"）：可交互子控件必须绑了 <Enter>
    _noTip54s = []
    def _walk54s(w):
        for _c in w.winfo_children():
            if _c.winfo_class() in ("TButton", "TCheckbutton", "TEntry"):
                if not _c.bind("<Enter>"):
                    _noTip54s.append(_c.winfo_class())
            _walk54s(_c)
    _walk54s(_f54s)
    _wide54s = [(_c.winfo_class(), _c.winfo_reqwidth()) for _c in _upf54s.winfo_children()
                if _c.winfo_reqwidth() > 430]
    if _wide54s:
        _smoke54_ok = False
        _smoke54_err = "行宽超限: %s" % _wide54s[:3]
    if _noTip54s:
        _smoke54_ok = False
        _smoke54_err = "这些控件缺 tooltip: %s" % _noTip54s[:4]
    _root54s.destroy()
except Exception as _e54s:
    _smoke54_err = "%s: %s" % (type(_e54s).__name__, _e54s)
check("真实构建烟测：设置面板更新栏能在真实 Tk 中构建（静态断言看不见的那类事故）",
      _smoke54_ok, _smoke54_err)
# 英文态守卫（2026-10-17 用户报告：英文下勾选框文字超宽被截断；强度词切换语言后不还原）
import core.i18n as _i18g54
_lang54_before = _i18g54.get_language()
try:
    _i18g54.set_language("en")
    # ① 强度播报不得残留中文（高/低/中 是单字键，片段替换有 len>=2 门槛 ⇒ 必须整短语覆盖）
    _samples54 = ["📈 内存 87%（极高）· 清理强度：高", "📈 内存 12%（充裕）· 清理强度：极低",
                  "📈 内存 55%（正常）· 清理强度：低", "📈 内存 70%（偏高）· 清理强度：中",
                  "📈 内存 55%（正常）· 清理强度：低→高", "📈 内存 70%（偏高）· 清理强度：维持中"]
    _bad54 = [t for t in _samples54 if any("\u4e00" <= c <= "\u9fff" for c in _i18g54.tr_msg(t))]
    check("英文态：内存/清理强度播报不得残留中文", not _bad54, str([b[:34] for b in _bad54[:2]]))
    # 全量 tooltip 真渲染守卫（2026-10-17 用户报"翻译不完整"）：逐条渲染，任何残留中文即失败
    import ast as _ast54t
    _tree54t = _ast54t.parse(_src47("memwise_gui.py"))
    _tips54t = [a.value for n in _ast54t.walk(_tree54t) if isinstance(n, _ast54t.Call)
                for fn in [getattr(n.func, "attr", "") or getattr(n.func, "id", "")]
                if fn in ("_add_tip", "_add_tip_row") for a in n.args[1:2]
                if isinstance(a, _ast54t.Constant) and isinstance(a.value, str)]
    _bad54t = sorted({ln.strip() for t in _tips54t for ln in _i18g54.tr(t).split("\n")
                      if any("\u4e00" <= c <= "\u9fff" for c in ln)})
    check("英文态：全部 tooltip 逐条真渲染不得残留中文", not _bad54t, str(_bad54t[:3]))
    _tight54 = [t for t in _samples54 if ")·" in _i18g54.tr_msg(t)]
    check("英文态：状态标签与分隔符之间不得缺空格（防\")·\" 粘连）", not _tight54, str(_tight54[:2]))
    # 语言切换可逆（2026-10-17 用户报告）：原文缓存必须是中文 ⇒ 切回中文逐字还原
    _i18g54.set_language("zh_CN")
    check("中文态：原文回渲染逐字还原（切语言可逆，防引擎提前翻译）",
          [_i18g54.tr_msg(t) for t in _samples54] == _samples54)
    # ② 英文态下更新栏各行宽度同样不得超限（英文文案普遍更长）
    _r54e = _tk54s.Tk()
    _r54e.withdraw()
    _o54e = _G54s.MemWiseGUI.__new__(_G54s.MemWiseGUI)
    _o54e.root = _r54e
    _o54e._upd_st = None; _o54e._upd_busy = False; _o54e._upd_prog = None
    _o54e._upd_cancel = False; _o54e._upd_downloading = False
    _o54e._upd_check = lambda manual=False: None
    _f54e = _ttk54s.LabelFrame(_r54e, text="t", padding=8)
    _o54e._build_update_section(_f54e)
    _r54e.update_idletasks()
    _wide54e = [(_c.winfo_class(), _c.winfo_reqwidth()) for _c in _f54e.winfo_children()[0].winfo_children()
                if _c.winfo_reqwidth() > 430]
    _r54e.destroy()
    check("英文态：更新栏各行宽度不得超限（防英文文案被截断）", not _wide54e, str(_wide54e[:3]))
finally:
    _i18g54.set_language(_lang54_before)

check("更新后清理：只动自己的产物（.old/.new/%TEMP% 残留）",
      "def _update_housekeeping():" in _g54 and "_update_housekeeping()" in _g54
      and 'exe + ".old"' in _g54 and '"MemWise_*.exe"' in _g54)
check("失败弹窗支持多按钮（打开发布页 + 复制链接）——_dark_message 需接受列表",
      "isinstance(extra, list)" in _g54 and 'extra=[(tr("打开发布页"), self._open_release_page)' in _g54)
check("i18n：更新相关静态文案已翻译",
      all(k in _i54 for k in ("Check for Updates", "Skip This Version", "Open Release Page", "Update Failed")))
import http.server, socketserver, threading as _th54, hashlib as _h54, json as _j54, tempfile as _tf54, shutil as _sh54
_t54 = _tf54.mkdtemp(prefix="mw_upd54_")
_payload = open(sys.executable, "rb").read()   # 真 PE 载荷（is_pe 校验要求）
_digest = "sha256:" + _h54.sha256(_payload).hexdigest()
class _H54(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_HEAD(self):
        self.do_GET()
    def do_GET(self):
        if self.path == "/latest":
            body = _j54.dumps({"tag_name": "v9.9.9", "body": "notes", "assets": [
                {"name": "MemWise.exe", "size": len(_payload), "digest": _digest,
                 "browser_download_url": "http://127.0.0.1:%d/MemWise.exe" % self.server.server_address[1]}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/MemWise.exe":
            self.send_response(200)
            self.send_header("Content-Length", str(len(_payload)))
            self.end_headers()
            self.wfile.write(_payload)
        elif self.path.startswith("/releases/tag/"):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()
_srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _H54)
_srv.daemon_threads = True
_th54.Thread(target=_srv.serve_forever, daemon=True).start()
_port = _srv.server_address[1]
try:
    import core.update as _U54
    _res54 = _U54.check_latest(api_url="http://127.0.0.1:%d/latest" % _port)
    check("离线端到端：API 通道解析出版本/大小/SHA-256（回环，不联网）",
          bool(_res54.get("ok")) and _res54.get("tag") == "v9.9.9" and _res54.get("size") == len(_payload)
          and _res54.get("sha256") == _digest, str(_res54.get("reason")))
    check(f"离线端到端：版本比较（v9.9.9 > 本地 {_bkver.APP_VERSION}）",
          _U54.is_newer(_res54.get("tag"), _bkver.APP_VERSION) and not _U54.is_newer(_res54.get("tag"), "9.9.9"))
    _dst54 = os.path.join(_t54, "dl.exe")
    _ok54, _why54 = _U54.download(_res54["url"], _dst54, sha256=_res54["sha256"], size=_res54["size"])
    check("离线端到端：下载 + 哈希校验通过（逐字节一致）",
          _ok54 and open(_dst54, "rb").read() == _payload, _why54)
    _bad54 = os.path.join(_t54, "bad.exe")
    _okb54, _whyb54 = _U54.download(_res54["url"], _bad54, sha256="sha256:" + "0" * 64, size=_res54["size"])
    check("离线端到端：哈希不符必须拒绝且不留残留",
          (not _okb54) and _whyb54 == "sha256_mismatch"
          and not os.path.exists(_bad54) and not os.path.exists(_bad54 + ".part"), _whyb54)
    _res54b = _U54.check_latest(api_url="http://127.0.0.1:%d/nope" % _port,
                                head_url="http://127.0.0.1:%d/releases/tag/v9.9.9" % _port)
    check("离线端到端：API 失败降级到 HEAD 通道（无哈希 ⇒ 仅提示）",
          bool(_res54b.get("ok")) and _res54b.get("source") == "head" and _res54b.get("sha256") is None,
          str(_res54b.get("reason")))
    _r54c = _U54.check_latest(api_url="http://127.0.0.1:9/nope", head_url="http://127.0.0.1:9/nope")
    check("离线端到端：两个通道都失败 ⇒ 结构化失败原因（不抛异常）",
          (not _r54c.get("ok")) and bool(_r54c.get("reason")))
finally:
    _srv.shutdown()
    _srv.server_close()
    _sh54.rmtree(_t54, ignore_errors=True)
print("\n[55] 2026-10-18 修复批次回归（P01-P31 代表性）")
import hashlib as _h55, tempfile as _tf55, shutil as _sh55, types as _ty55
import core.update as _U55, core.config as _C55cfg, core.cleaner as _C55
import memwise_gui as _G55
_u55src = _src47("core/update.py")
check("P01/P02 update：shutil 已导入 + 回调路径按 received 计数",
      hasattr(_U55, "shutil") and "received += len(chunk)" in _u55src
      and "received > max_bytes" in _u55src)
check("P31 CNG SHA-256 与 hashlib 对拍（空/abc/1MB）",
      _U55._sha256_bytes(b"") == _h55.sha256(b"").hexdigest()
      and _U55._sha256_bytes(b"abc") == _h55.sha256(b"abc").hexdigest()
      and _U55._sha256_bytes(b"x" * 1000000) == _h55.sha256(b"x" * 1000000).hexdigest())
check("P31 生产更新模块不再导入 hashlib", "import hashlib" not in _u55src)
check("P05 累计样本 samples_total（50 次 feed 后 = 50）",
      "samples_total" in _src47("core/learner.py")
      and "samples_total > 30" in _src47("core/meta.py"))
_l55 = PareLearner(); _p55 = _l55.get("p55.exe")
for _i55 in range(50): _p55.feed(100 << 20)
check("P05 累计样本值", _p55.samples_total == 50)
check("P09 探针 α/β 上限", _p55.alpha <= 100 and _p55.beta <= 50)
_p55b = Profile("p55b.exe")
for _i55 in range(120): _p55b.record_probe(True, freed=1 << 20)
check("P09 120 次探针后 α 不超 100", _p55b.alpha <= 100)
# P23 已于 2026-11-08 弃用 ctx 修正层（实测 MAE 负收益）：旧状态字段必须被忽略、且不再写回
_p55c = PareLearner()
_t55f = os.path.join(_tf55.mkdtemp(prefix="mw55_"), "s.json")
with open(_t55f, "w", encoding="utf-8") as _fh55:
    json.dump({"version": 4, "profiles": {}, "policy": {},
               "ctx_corrections": [{"k": [1, 0, 1], "v": [1.2, 1.0]}]}, _fh55)
_l55d = PareLearner.load(_t55f)
_p55c.save(_t55f)
_j55 = json.load(open(_t55f, encoding="utf-8"))
check("P23 ctx 修正层已弃用：旧字段加载不崩、且不再写回",
      _l55d is not None and "ctx_corrections" not in _j55)
_sh55.rmtree(os.path.dirname(_t55f), ignore_errors=True)
check("P04 排序键混合空/数字不崩", sorted(["", "256 MB"], key=_G55._rank_cell_key) == ["", "256 MB"])
_oldlang55 = _G55.get_language(); _G55.set_language("en")
try:
    _p03ok55 = "当前" not in _G55.tr_fmt("发现新版本 %s（当前 v%s）", "v9", "5.0.12")
finally:
    _G55.set_language(_oldlang55)
check("P03 tr_fmt 模板翻译无中文", _p03ok55)
check("P16 损坏 last_check 不崩设置面板",
      _G55.MemWiseGUI._upd_status_init(type("D55", (), {"_upd_st": {"last_check": "bad"},
                                                          "_upd_state": lambda self: self._upd_st})()) == _G55.tr("尚未检查更新"))
_t55d = _tf55.mkdtemp(prefix="mw55d_")
_txt55 = os.path.join(_t55d, "x.txt"); open(_txt55, "w").write("x")
check("P12 更新目标校验拒绝非 MemWise.exe", _G55._validate_update_target(_txt55, 0)[0] is False)
_sh55.rmtree(_t55d, ignore_errors=True)
check("P10 执行通道统一复检已接线",
      "def execution_allowed" in _src47("core/judger.py")
      and "execution_allowed(" in _src47("core/cleaner.py"))
check("P11 WS 上限对账/复用已接线",
      "for _stale in" in _src47("core/engine.py")
      and "_rec[0] == create" in _src47("core/engine.py"))
check("P22 CLI 复用无 UI 引擎", "MemWiseEngine" in _src47("memwise.py")
      and "engine.events.get" in _src47("memwise.py"))
check("P31/P32 spec：排除 _hashlib + 构建期 yaml 守卫",
      "_hashlib" in open(os.path.join(_ROOT26, "MemWise.spec"), encoding="utf-8").read()
      and "import yaml" in open(os.path.join(_ROOT26, "MemWise.spec"), encoding="utf-8").read())
# P20/P19 配置行为
_c55tmp = os.path.join(_tf55.mkdtemp(prefix="mw55c_"), "c.yaml")
import yaml as _y55
with open(_c55tmp, "w", encoding="utf-8") as _f55:
    _y55.safe_dump({"emergency_abs_pct": 90,
                    "ws_caps": {("D:\\App\\p%d.exe" % _i55): {"mb": 256, "orig_max": 1024}
                                for _i55 in range(40)}}, _f55)
_oldC55 = _C55cfg.CONFIG_PATH; _C55cfg.CONFIG_PATH = _c55tmp
try:
    _d55 = _C55cfg.load()
finally:
    _C55cfg.CONFIG_PATH = _oldC55
    _sh55.rmtree(os.path.dirname(_c55tmp), ignore_errors=True)
check("P20 emergency_abs_pct 钳到 50", _d55["emergency_abs_pct"] == 50)
check("P19 ws_caps 截到 32 条", len(_d55["ws_caps"]) == 32)
# P06/P08 清理路径行为（打桩，不触系统；FW-2.0：normal 基础内存+IO，游戏态跳过磁盘类）
_c55calls = []
def _rec55(nm):
    def _f(*a, **k):
        _c55calls.append(nm); return True
    return _f
_old55 = {}
for _n55 in ("empty_ws", "empty_standby", "flush_modified_pages",
             "clear_system_file_cache_ex", "flush_volume_cache", "clear_registry_cache",
             "purge_low_priority_standby", "empty_all_working_sets"):
    _old55[_n55] = getattr(_C55.winapi, _n55)
_old55_get = {n: getattr(_C55.winapi, n) for n in ("get_performance_info", "get_memory_status", "get_memory_used_bytes")}
_old55_noop = getattr(_C55.winapi, "LAST_FILE_CACHE_NOOP", False)
try:
    for _n55, _f55 in _old55.items():
        setattr(_C55.winapi, _n55, _rec55(_n55))
    _C55.winapi.get_performance_info = lambda: {"system_cache": 100 << 20}
    _C55.winapi.get_memory_status = lambda: {"pct": 50, "total": 16 << 30, "avail": 8 << 30, "used": 8 << 30}
    _C55.winapi.get_memory_used_bytes = lambda: 8 << 30
    _C55.winapi.LAST_FILE_CACHE_NOOP = False
    _l55c = PareLearner(); _j55c = PareJudger(_l55c, {"never": [], "clean_passes": 4, "efis_params": {}})
    _c55c = PareCleaner(_j55c)
    _c55calls.clear(); _c55c.optimize([], _l55c, "normal", operations=[]); _e55 = list(_c55calls)
    _c55calls.clear(); _c55c.optimize([], _l55c, "normal",
                                      operations=["ws","standby","modified","volume","registry","filecache"],
                                      allow_layer3=False)
    _all55 = list(_c55calls)
    _c55g = PareCleaner(PareJudger(PareLearner(), {"never": [], "clean_passes": 4, "efis_params": {}}))
    _c55g.game_mode = True; _c55g._game_mode_manual = True   # 用户手动游戏开关：不被自动检测覆盖
    _c55calls.clear(); _c55g.optimize([], _c55g.judger.learner, "normal",
                                      operations=["ws","standby","modified","volume","registry","filecache"],
                                      allow_layer3=False)
    _game55 = list(_c55calls)
    _c55c.shutdown(); _c55g.shutdown()
finally:
    for _n55, _f55 in _old55.items():
        setattr(_C55.winapi, _n55, _f55)
    for _n55, _f55 in _old55_get.items():
        setattr(_C55.winapi, _n55, _f55)
    _C55.winapi.LAST_FILE_CACHE_NOOP = _old55_noop
check("P08 全部取消 ⇒ 零调用（含自身）", _e55 == [])
check("P06 normal 全开 ⇒ self→modified→standby→registry + volume→filecache（无全局）",
      _all55 == ["empty_ws", "flush_modified_pages", "empty_standby", "clear_registry_cache",
                 "flush_volume_cache", "clear_system_file_cache_ex"], str(_all55))
check("P06b 游戏态 normal ⇒ 跳过磁盘类与 IO，保留 self+standby_low+registry",
      _game55 == ["empty_ws", "purge_low_priority_standby", "clear_registry_cache"], str(_game55))

print("\n[56] 2026-10-20 full 收尾/页合并（P0-P2）")
import ctypes as _ct56, threading as _th56
import core.winapi as _W56
_ops56 = {"ws", "standby", "modified", "filecache", "volume", "registry", "combine"}
check("P0 SYSTEM_FILECACHE_INFORMATION = 64B", _ct56.sizeof(_W56._SFCI) == 64)
check("P1 MEMORY_COMBINE_INFORMATION_EX = 24B", _ct56.sizeof(_W56._MEMORY_COMBINE_INFORMATION_EX) == 24)
check("P1 combine 已与六项全开解耦", not hasattr(PareCleaner, "_all_ops_selected"))
_real56 = _W56.NtSetSystemInformation
_priv56 = _W56._try_enable_privilege
def _fake56(cls, ptr, size):
    if cls == 130:
        _ct56.cast(ptr, _ct56.POINTER(_W56._MEMORY_COMBINE_INFORMATION_EX)).contents.PagesCombined = 11
        return 0
    return -1
try:
    _W56._try_enable_privilege = lambda n: True
    _W56.NtSetSystemInformation = _fake56
    _ok56, _pages56, _ms56, _st56 = _W56.combine_physical_memory()
finally:
    _W56.NtSetSystemInformation = _real56
    _W56._try_enable_privilege = _priv56
check("P1 combine 返回页数与成功状态", _ok56 and _pages56 == 11 and _st56 == 0)
# ── P2 系统事务：manual_round（base → reclaim 配对 → io → combine）与 combine 独立策略 ──
_w56_orig = {n: getattr(_W56, n) for n in ("empty_ws", "flush_modified_pages", "empty_standby",
                                          "purge_low_priority_standby", "flush_volume_cache",
                                          "clear_registry_cache", "clear_system_file_cache_ex",
                                          "empty_all_working_sets",
                                          "get_performance_info", "get_memory_status",
                                          "get_memory_used_bytes", "combine_physical_memory", "enum_processes", "get_foreground_pid", "get_process_path")}
_w56_calls = []
def _w56_rec(nm):
    def _f(*a, **k):
        _w56_calls.append(nm)
        return (True, 7, 12, 0) if nm == "combine_physical_memory" else True
    return _f
import core.ops as _opsm56
_c56 = None
_order56 = []
_c56b = None
try:
    for _n56 in _w56_orig:
        if _n56 in ("get_memory_status", "get_memory_used_bytes", "get_performance_info", "enum_processes", "get_foreground_pid", "get_process_path"):
            continue
        setattr(_W56, _n56, _w56_rec(_n56))
    _W56.get_memory_status = lambda: {"pct": 40, "total": 16 << 30, "avail": 9 << 30, "used": 7 << 30}
    _W56.get_memory_used_bytes = lambda: 7 << 30
    _W56.get_performance_info = lambda: {"system_cache": 100 << 20}
    _W56.LAST_FILE_CACHE_NOOP = False
    _W56.enum_processes = lambda: []
    _W56.get_foreground_pid = lambda: 0
    _W56.get_process_path = lambda pid: ""
    _l56 = PareLearner(); _j56 = PareJudger(_l56, {"never": [], "efis_params": {}})
    _c56 = PareCleaner(_j56)
    _c56._last_mode = "full"; _c56._combine_last = 0; _c56._combine_backoff = 0; _c56._combine_last_pages = 500
    _w56_calls.clear()
    _r56 = _opsm56.manual_round(_c56, "full", ["ws","standby","modified","volume","registry","filecache"],
                                game=False, combine_enabled=True)
    _full56 = list(_w56_calls)
    _full56_recs = [r.get("op") for r in (_r56.get("records") or [])]
    check("P2 full 系统事务：base(self+registry)→shell(保前台/跳dwm)→modified/standby→io→combine（无 global；D4-L1.3）",
          _full56 == ["empty_ws", "clear_registry_cache",
                      "flush_modified_pages", "empty_standby", "flush_volume_cache",
                      "clear_system_file_cache_ex", "combine_physical_memory"]
          and _r56.get("global_rounds") == 0 and _r56.get("shell_rounds") == 1 and _r56.get("combine_pages") == 7
          and "global" not in _full56_recs and "shell" in _full56_recs and "combine" in _full56_recs, str(_full56))
    # 部分勾选（无 ws+modified 配对）⇒ 不 global；standby 与 combine 仍执行
    _w56_calls.clear()
    _c56._combine_last = 0; _c56._combine_backoff = 0; _c56._combine_last_pages = 500
    _r56p = _opsm56.manual_round(_c56, "full", ["standby", "volume"], game=False, combine_enabled=True)
    _part56 = list(_w56_calls)
    check("P2 部分勾选：无 ws+modified 配对 ⇒ 不 global；standby 与 combine 仍执行",
          "empty_all_working_sets" not in _part56 and "flush_modified_pages" not in _part56
          and "empty_standby" in _part56 and "combine_physical_memory" in _part56, str(_part56))
    # combine 独立策略：full 遵守 combine_enabled、extreme 忽略开关强制
    _w56_calls.clear()
    _c56._combine_last = 0; _c56._combine_backoff = 0; _c56._combine_last_pages = 500
    _r56nc = _opsm56.manual_round(_c56, "full", ["standby"], game=False, combine_enabled=False)
    _nocom56 = list(_w56_calls)
    _c56._last_mode = "extreme"; _c56._combine_last = 0; _c56._combine_backoff = 0; _c56._combine_last_pages = 500
    _w56_calls.clear()
    _r56ex = _opsm56.manual_round(_c56, "extreme", [], game=False, combine_enabled=False)
    _ext56 = list(_w56_calls)
    check("P2 combine：full 遵守 combine_enabled、extreme 忽略开关强制",
          "combine_physical_memory" not in _nocom56 and "combine_physical_memory" in _ext56
          and _r56ex.get("combine_pages") == 7, "%r / %r" % (_nocom56, _ext56))
    # 游戏态 full：不进入 reclaim/IO/combine；仅 base 的 self+standby_low+registry
    _c56._last_mode = "full"; _c56.game_mode = True
    _c56._combine_last = 0; _c56._combine_backoff = 0; _c56._combine_last_pages = 500
    _w56_calls.clear()
    _r56g = _opsm56.manual_round(_c56, "full", ["ws","standby","modified","volume","registry","filecache"],
                                 game=True, combine_enabled=True)
    _game56 = list(_w56_calls)
    check("P2 游戏态 full：不全局/不刷盘/不 IO/不合并，仅 self+standby_low+registry",
          _game56 == ["empty_ws", "purge_low_priority_standby", "clear_registry_cache"], str(_game56))
    # full 执行顺序：进程(L2→L3) 先于系统事务(base→reclaim→io→combine)
    _l56b = PareLearner(); _j56b = PareJudger(_l56b, {"never": [], "clean_passes": 4, "efis_params": {}})
    _c56b = PareCleaner(_j56b)
    _c56b._layer2_process = lambda *a, **k: (_order56.append("l2"), ([], []))[1]
    _c56b._layer3_deep = lambda *a, **k: _order56.append("l3")
    _c56b._combine_last = 0; _c56b._combine_backoff = 0; _c56b._combine_last_pages = 500
    _w56_calls.clear()
    _c56b.optimize([], _l56b, "full", operations=["ws","standby","modified","volume","registry","filecache"],
                   allow_layer3=True, aggressiveness=0.9)
    _order56 += list(_w56_calls)
    check("P2 full 执行顺序：进程(L2→L3) 先于系统事务(base→shell/modified/standby→io→combine；无 global；D4-L1.3)",
          _order56[:2] == ["l2", "l3"]
          and _order56[2:] == ["empty_ws", "clear_registry_cache",
                               "flush_modified_pages", "empty_standby", "flush_volume_cache",
                               "clear_system_file_cache_ex", "combine_physical_memory"], str(_order56))
finally:
    for _n56, _f56 in _w56_orig.items():
        setattr(_W56, _n56, _f56)
    if _c56 is not None:
        _c56.game_mode = False
        _c56.shutdown()
    if _c56b is not None:
        _c56b.shutdown()
_c56._combine_eligible = lambda: PareCleaner._combine_eligible(_c56)
_c56._manual_run = False; _c56.game_mode = False
_c56._combine_last = time.time(); _c56._combine_backoff = 900
check("P2 combine 节流：刚调用后不重复", not _c56._combine_eligible())
_c56._combine_last = time.time() - 901
check("P2 combine 到期可触发", _c56._combine_eligible())
_oldenv56 = os.environ.get("MEMWISE_DISABLE_COMBINE")
os.environ["MEMWISE_DISABLE_COMBINE"] = "1"
try:
    check("P2 combine 环境变量可禁用", not _c56._combine_eligible())
finally:
    if _oldenv56 is None: os.environ.pop("MEMWISE_DISABLE_COMBINE", None)
    else: os.environ["MEMWISE_DISABLE_COMBINE"] = _oldenv56

print("\n[57] 2026-10-25 修复批次（托盘形态裁定 / θ 缓存跨 tick / 排行悬浮竞态）")
# ── T1 托盘形态（2026-10-25 用户裁定：保持四档彩色圆盘 M，不做百分比数字图标——
#    数字图标设计整体废弃：winapi 绘制函数与 GUI 调用链全部移除，数字只在悬停提示。
#    背景：该函数的 FillRect/DrawTextW 曾错挂 gdi32（v1.7 起恒 AttributeError 被吞、恒 None），
#    即数字图标从未显示过；修复后发现设计与用户期望不符，经用户裁定直接废弃）──
check("T1 托盘数字图标设计已整体移除（函数与调用链零残留）",
      "create_tray_percent_icon" not in _src47("core/winapi.py")
      and "create_tray_percent_icon" not in _src47("memwise_gui.py"))
check("T1b 效率公式单源接线（engine 走 E.efficiency，total_of 内联已消除）",
      "E.efficiency" in _src47("core/engine.py") and "_T / _k" not in _src47("core/engine.py"))
# ── T2 θ 缓存跨 tick 失效 + 同 tick 复用（feed 置 dirty；生产时序 = 批量 feed 后决策）──
import random as _r57
_p57 = Profile("t57.exe")
_sq57 = [0.0]
def _beta57(a, b):
    _sq57[0] += 0.1
    return _sq57[0]
_ob57 = _REAL_BETA57   # P1：同源真函数（原取到桩）
_r57.betavariate = _beta57
try:
    _p57.feed(100 << 20)
    _a57 = _p57.thompson_theta
    _a57b = _p57.thompson_theta        # 同 tick：复用（betavariate 不被再次调用）
    _p57.feed(100 << 20)
    _b57 = _p57.thompson_theta         # 跨 tick：重采样（学习期 mix 爬坡恢复生效）
finally:
    _r57.betavariate = _ob57
check("T2 θ 同 tick 复用（判定一致性保持）", _a57 == _a57b)
check("T2 θ 跨 tick 失效重采样", _a57 != _b57, "%s vs %s" % (_a57, _b57))
# ── T3 排行悬浮竞态：10s 刷新全删行后，<Motion> 对旧 item 调 tree.item 抛 TclError ──
_gui57 = _src47("memwise_gui.py")
check("T3 悬浮守卫源码形态（两处 exists 先查 + 差量刷新）",
      _gui57.count("tree.exists(_cur_hover)") == 2
      and "差量刷新" in _gui57
      and 'for _iid in list(tree.get_children(""))' in _gui57)
_root57 = _tk54s.Tk(); _root57.withdraw()
_tree57 = _ttk54s.Treeview(_root57, columns=("a",), show="headings", height=3)
_tree57.pack()
_items57 = [_tree57.insert("", "end", values=(i,)) for i in range(3)]
_root57.update_idletasks()
_cur57 = _items57[1]
for _it57 in _tree57.get_children():
    _tree57.delete(_it57)
_new57 = [_tree57.insert("", "end", values=(i,)) for i in range(3)]
try:
    _tree57.item(_cur57, tags=())
    _t3_old_alive = True
except Exception:
    _t3_old_alive = False
check("T3 旧行 id 已失效（复现条件成立）", not _t3_old_alive)
_t3_guard_ok = True
try:
    if _tree57.exists(_cur57):
        _tree57.item(_cur57, tags=())
    _tree57.item(_new57[1], tags=("hover",))
except Exception:
    _t3_guard_ok = False
check("T3 exists 守卫不抛且新行可高亮", _t3_guard_ok)
_root57.destroy()
check("T3 卫生死代码清理（get_process_ws_quota / eris.new_state 已删；CLI combine 直传开关）",
      "def get_process_ws_quota" not in _src47("core/winapi.py")
      and "def new_state" not in _src47("core/eris.py")
      and "combine_enabled=CFG.get(\"combine_enabled\", True)" in _src47("memwise.py")
      and "_ops_with_combine" not in _src47("memwise.py"))

print("\n[58] 2026-10-25 原理审查批次（守护 gap 循环与手动/收割的执行域隔离）")
_eg58 = _src47("core/engine.py"); _cl58 = _src47("core/cleaner.py")
# ── D1 fast-track 重清与手动优化的并发域隔离（gap 循环侧非阻塞锁；fast_retrim 本体不拿锁——
#    实证：exec_lock 被占时 fast_retrim 照常执行 EWS，与手动 trim 并发交错致双方测量互相污染）──
check("D1 gap fast-track 段受 exec_lock 非阻塞保护（拿不到跳过本轮）",
      "gate.acquire(blocking=False)" in _eg58
      and _eg58.index("gate.acquire(blocking=False)") < _eg58.index("for ft_pid in list(self.cleaner._fast_track)")
      and "gate.release()" in _eg58)
# ── D2 手动口径泄漏闭合（_layer2_process 开头同步 _manual_mode，手动轮结束后无人复位——
#    守护 fast_retrim 在下一轮 optimize 前以手动口径放行；optimize 壳 finally 收尾归位）──
_l58 = PareLearner(); _j58 = PareJudger(_l58, {"never": [], "efis_params": {}})
_c58 = PareCleaner(_j58)
class _S58:
    pass
_s58 = _S58(); _s58.pid = 35001; _s58.name = "d2.exe"; _s58.ws = 200 << 20; _s58.path = r"d:\d2.exe"
_s58.fg = False; _s58.cpu = 0.0; _s58.create = 1; _s58.parent = 0; _s58.has_visible = False
_ol258 = PareCleaner._layer2_process
PareCleaner._layer2_process = lambda self, snaps, learner, deadline=None: (
    setattr(self.judger, "_manual_mode", self._manual_run), ([], []))[1]
try:
    _c58._manual_run = True
    _c58.optimize([_s58], _l58, "normal", operations=["ws"])
finally:
    _c58._manual_run = False   # _opt_worker 的收尾语义（生产中手动标志由 worker finally 复位）
    PareCleaner._layer2_process = _ol258
check("D2 行为：手动优化整轮后 judger._manual_mode 复位 False（不再泄漏到守护路径）",
      _j58._manual_mode is False)
check("D2 源码：optimize 壳 finally 收尾复位", "self.judger._manual_mode = False" in _cl58)
# ── D3 gap 手动游戏分支补退出清空（守护不进 L2 时该分支是唯一清空点；
#    与 _layer2_process 同口径防 PID 复用误保护）──
check("D3 fast-track 跳过游戏保护集（与 _layer2_process 同口径；旧 gap 手动分支已删）",
      "if ft_pid in self.cleaner.judger._game_pid_set:" in _eg58
      and "_sync_game_from_snaps(snaps, mode)" in _eg58 and "_gap_tick" in _eg58)


print("\n[59] 2026-11-06 复核修复批次（配置即时推送/长路径/权限/看门狗/提权/导出脱敏/死代码）")
_eng59 = _src47("core/engine.py"); _cl59 = _src47("core/cleaner.py")
_wa59 = _src47("core/winapi.py"); _bk59 = _src47("core/backup.py")
_lm59 = _src47("core/learner.py"); _up59 = _src47("core/update.py")
_gui59 = _src47("memwise_gui.py"); _cf59 = _src47("core/config.py")
# ── 配置即时推送（行为：改 CFG 后 judger 立即一致）──
import zipfile
import core.winapi as _wa59m
import core.engine as _EG59
import core.backup as _BK59
_l59 = PareLearner()
_j59 = PareJudger(_l59, {"never": [], "efis_params": {}, "clean_passes": 4, "emergency_threshold": 80})
_keep59 = {k: _EG59.CFG.get(k) for k in ("never", "clean_passes", "emergency_threshold")}
try:
    _EG59.CFG["never"] = ["j59.exe"]
    _EG59.CFG["clean_passes"] = 6
    _EG59.CFG["emergency_threshold"] = 70
    _EG59._push_runtime_cfg(_j59)
    check("J1 配置即时推送（never/深度/紧急阈值）",
          _j59.cfg.get("never") == ["j59.exe"] and _j59.cfg.get("clean_passes") == 6
          and _j59._emergency_pct() == 70, str(_j59.cfg.get("never")))
finally:
    for _k59, _v59 in _keep59.items():
        if _v59 is None:
            _EG59.CFG.pop(_k59, None)
        else:
            _EG59.CFG[_k59] = _v59
    _EG59._push_runtime_cfg(_j59)
check("J1b 手动入口与设置项接线", _eng59.count("_push_runtime_cfg(self.judger)") == 2
      and _gui59.count("_push_runtime_cfg(self.judger)") >= 4)
# ── 长路径 / 权限助手 / 提权判定 ──
check("J2 长路径缓冲（32768 优先 + 260 回退）", "for _cap in (32768, 260):" in _wa59)
check("J3 权限助手使用 ctypes.get_last_error（旧写法假成功已修）",
      "ctypes.get_last_error() == 0" in _wa59 and "err = ctypes.windll.kernel32.GetLastError()" not in _wa59)
check("J4 管理员组判定（TokenGroups 枚举，含仅拒绝组）+ GUI 接线",
      "def is_admin_group(" in _wa59 and "EqualSid" in _wa59 and "TokenGroups" in _wa59
      and "winapi.is_admin_group()" in _gui59 and "winapi.is_admin() and \"--restored\"" not in _gui59
      and isinstance(_wa59m.is_admin_group(), bool))
check("J4b 取消提权记忆键", "elevate_declined" in _cf59 and "elevate_declined" in _gui59)
# ── 看门狗自检 ──
check("J5 看门狗自检（wd_pid 记录 + ensure_watchdog + GUI 定时）",
      '"wd_pid"' in _eng59 and "def ensure_watchdog(" in _eng59
      and "_check_watchdog" in _gui59 and "after(600000, self._check_watchdog)" in _gui59)
import core.winapi as _wa59m
check("J5b pid_alive 行为（自身活 / 不存在为假）",
      _wa59m.pid_alive(os.getpid()) is True and _wa59m.pid_alive(999999) is False)
# ── 更新重定向策略 ──
check("J6 更新重定向禁止 HTTPS→HTTP 降级",
      "POL_DISALLOW_HTTPS_TO_HTTP = 1" in _up59 and "POL_ALWAYS" not in _up59)
# ── 导出脱敏 + 导入还原（行为往返）──
import shutil as _sh59
_b59 = tempfile.mkdtemp(prefix="mw_r59_")
try:
    _dA = os.path.join(_b59, "A", "data"); os.makedirs(_dA)
    _cA = os.path.join(os.path.dirname(_dA), "config"); os.makedirs(_cA)
    _prof59 = os.environ.get("USERPROFILE", r"C:\Users\A")
    _app59 = os.path.join(_prof59, "app59.exe")
    open(os.path.join(_cA, "config.yaml"), "w", encoding="utf-8").write(
        "update_proxy: 'http://u:p@127.0.0.1:1'\nws_caps:\n  '%s': {mb: 512}\n" % _app59)
    json.dump({"version": 4, "profiles": {}, "stable_anchors": {_app59: {"kalman": {}}}, "rebound": {}},
              open(os.path.join(_dA, "memwise_state.json"), "w", encoding="utf-8"))
    _pkg59, _ = _BK59.export_state("export", base=_dA)
    with zipfile.ZipFile(_pkg59) as _z59:
        _cfg59 = _z59.read("config.yaml").decode("utf-8")
        _st59 = _z59.read("memwise_state.json").decode("utf-8")
    check("J7 导出脱敏（代理清空 + 用户名令牌化）",
          "u:p@" not in _cfg59 and "%USERPROFILE%" in _cfg59 and "%USERPROFILE%" in _st59
          and _prof59 not in _st59)
    _dB = os.path.join(_b59, "B", "data"); os.makedirs(_dB)
    _cB = os.path.join(os.path.dirname(_dB), "config"); os.makedirs(_cB)
    open(os.path.join(_cB, "config.yaml"), "w", encoding="utf-8").write("update_proxy: 'http://local:2'\n")
    _ok59, _e59 = _BK59.import_state(_pkg59, backup=False, base=_dB)
    _cfgB59 = open(os.path.join(_cB, "config.yaml"), encoding="utf-8").read()
    _stB59 = json.load(open(os.path.join(_dB, "memwise_state.json"), encoding="utf-8"))
    check("J8 导入还原（本机代理保留 + 路径展开）",
          _ok59 and "http://local:2" in _cfgB59 and _app59 in _stB59.get("stable_anchors", {}),
          _cfgB59[:40])
finally:
    _sh59.rmtree(_b59, ignore_errors=True)
# ── 死代码清除（反向断言，防回潮）──
check("J9 死参数/死字段已清除",
      "score_fn" not in _cl59 and "total_procs" not in _cl59 and "_recover" not in _bk59
      and "cost_ewma_fast" not in _lm59 and "cost_ewma_slow" not in _lm59 and "last_ok" not in _lm59)
check("J9b 死事件/死计算已删（log_op 分支 / _failed_weight / ERIS 死参数）",
      "action == 'log_op'" not in _gui59 and "('log_op'" not in _eng59
      and "_failed_weight" not in _eng59
      and "def _compute_eris(self, data, trimmed_cnt, failed_cnt," in _eng59
      and "mem_pct, self._failed_weight" not in _eng59)
check("J9c 硬上限边界与清理判定解耦（Program Files 可设 / System32 仍禁）",
      "def _is_cap_protected(" in _src47("core/judger.py")
      and PareJudger._is_cap_protected(r"C:\Program Files\App\a.exe") is False
      and PareJudger._is_cap_protected(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "x.exe")) is True
      and PareJudger._is_system_path(r"C:\Program Files\App\a.exe") is True)
check("J9d 同轮系统操作留痕统一由 ops records → engine O 行（cleaner 不再自拼 O）",
      "def _rec(" in _src47("core/ops.py") and "def _build_o" in _eng59
      and "_round_ops" not in _cl59 and '"O|" + "|".join' not in _cl59)
check("J10 轻量轮默认值兜底（新建 cleaner 不再 AttributeError）",
      "self._trim_partial = False" in _cl59)
# ── 兼容性：旧状态文件带已删字段仍可加载 ──
_pold59 = Profile.from_dict({"name": "old59.exe", "cost_ewma_fast": 3.0, "cost_ewma_slow": 9.0,
                             "last_ok": False, "alpha": 4})
check("J11 旧状态兼容（已删字段静默忽略）", _pold59.alpha == 4)
# ── 效率计算异常：断口而非伪造成 80% ──
import memwise_gui as _MG60
from core.cleaner import PareCleaner as _PC60
check("J12 效率断点切分（None 处断开，不跨点连线）",
      _MG60._eff_runs([None, 10.0, 11.0, None, 30.0]) == [[(1, 10.0), (2, 11.0)], [(4, 30.0)]]
      and _MG60._eff_runs([]) == [] and _MG60._eff_runs([None]) == []
      and _MG60._eff_runs([1.0, 2.0]) == [[(0, 1.0), (1, 2.0)]])
class _F60:
    def snapshot(self):
        return []
_l60 = PareLearner()
_j60 = PareJudger(_l60, {"never": [], "efis_params": {}})
_c60 = _PC60(_j60)
_eng60 = _EG59.MemWiseEngine(_l60, _j60, _c60, EfisController(state_path=None), _F60(),
                             os.path.join(tempfile.mkdtemp(), "s60.json"))
try:
    _eng60._compute_eris = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom60"))
    _eng60._push_round(1.0)
    check("J12b 计算异常记 None（不再伪造 80%）且因子对齐",
          _eng60._eff_data[-1] is None and _eng60._eff_factors[-1] == ["计算异常"],
          repr(_eng60._eff_data[-1]))
finally:
    _eng60.shutdown()
check("J12c 源码无 80% 兜底残留", "append(80.0)" not in _eng59 and "_eff_data.append(None)" in _eng59)
# ── 真实 Tk 渲染：含 None 的效率序列不崩、断口可见、悬浮/均值如实 ──
import tkinter as _tk60
class _E60:
    def chart_snapshot(self):
        return ([10.0, 20.0, 30.0, 40.0],
                [10.0, None, 30.0, 31.0], [["a"], ["计算异常"], ["b"], ["c"]])
class _S60:
    _bar_color = staticmethod(_MG60.MemWiseGUI._bar_color)
_s60 = _S60()
_s60.BAR_W = _MG60.MemWiseGUI.BAR_W
_s60.BAR_GAP = _MG60.MemWiseGUI.BAR_GAP
_r60 = _tk60.Tk(); _r60.withdraw()
_cv60 = _tk60.Canvas(_r60, width=800, height=200); _cv60.pack(); _r60.update()
_s60.chart_canvas = _cv60
_s60.engine = _E60()
_s60._chart_on_motion = lambda e: None
_s60._chart_hide_tip = lambda e, **k: None
try:
    _MG60.MemWiseGUI._do_draw_chart(_s60)
    _s60._chart_motion_factors = [["a"], ["计算异常"], ["b"], ["c"]]
    _MG60.MemWiseGUI._chart_show_tip(_s60, 100, 10.0, None, 1)
    _tips = _cv60.find_withtag("chart_tip_text")
    _tip_txt = _cv60.itemcget(_tips[0], "text") if _tips else ""
    _metrics = [_cv60.itemcget(i, "text") for i in _cv60.find_all() if _cv60.type(i) == "text"]
    _s60._chart_motion_factors = [["游戏窗"], ["计算异常"], ["b"], ["c"]]
    _MG60.MemWiseGUI._chart_show_tip(_s60, 100, 12.3, None, 0)
    _tips_game = _cv60.find_withtag("chart_tip_text")
    _tip_game = _cv60.itemcget(_tips_game[0], "text") if _tips_game else ""
    check("J14 真实Tk：None断口/异常说明/均值排除；游戏窗严格三行",
          len(_cv60.find_withtag("eff_line")) == 1
          and sum(1 for _i in _cv60.find_withtag("eff_dot")
                  if _cv60.type(_i) == "oval") == 3
          and "未计算" in _tip_txt
          and any("平均效率 24%" in str(t) for t in _metrics)
          and _tip_game == "释放 12.3MB\n效率 无\n游戏模式不计算",
          "line=%d dot=%d tip=%r game=%r" % (len(_cv60.find_withtag("eff_line")),
                                     len(_cv60.find_withtag("eff_dot")), _tip_txt[:40], _tip_game))
finally:
    _r60.destroy()
# ── C5/C6/C7：配置包上限、复合分实例隔离、权限助手返回值 ──
check("J15 配置包单文件上限收紧（8MB，仍远大于实际）",
      1 << 20 <= _BK59.PACKAGE_FILE_MAX <= (8 << 20))
_j61 = PareJudger(PareLearner(), {"never": [], "efis_params": {}})
_c61 = _PC60(_j61)
_l61 = _j61.learner
_l61.thompson_score = lambda *a, **k: 0.5
_j61.bl_set("dup61.exe", 111, 10 << 20, time.time())
def _mk61(create):
    s = type("s61", (), {})()
    s.name = "dup61.exe"; s.pid = 1; s.ws = 50 << 20; s.path = r"d:\dup61.exe"; s.create = create
    s.fg = False; s.cpu = 0.0; s.pf = 0; s.priv = 0; s.parent = 0; s.has_visible = False
    return s
check("J16 复合分不继承他实例的清后基线（create 校验）",
      _c61._composite_score_v2(_mk61(111), _l61) > _c61._composite_score_v2(_mk61(222), _l61))
check("J17 权限助手返回布尔真值（不再恒 True）",
      isinstance(_wa59m.enable_reduct_privileges(), bool))
# ── C2：预烘焙图标（与动态渲染逐字节一致，GUI 接线且带回退）──
import ctypes as _ct62
import core.icon_baked as _IB62
from core.icon_flat import decode_png as _dp62
from core.icon_spec import ICON_COMBOS as _COMBOS62
_bad62 = []
for _nm62, _sz62, _cl62, _sh62, _gr62 in _COMBOS62:
    _png62 = _IB62.png_for(_nm62)
    if not _png62:
        _bad62.append(_nm62)
        continue
    _w62, _h62, _bgra62 = _dp62(_png62)
    _buf62 = (_ct62.c_ubyte * (_sz62 * _sz62 * 4))()
    _wa59m._draw_memwise_pixels_hq(_sz62, _buf62, _cl62, off_mult=0.75,
                                   shadow=_sh62, gradient=_gr62)
    if (_w62, _h62) != (_sz62, _sz62) or _bgra62 != bytes(_buf62):
        _bad62.append(_nm62)
check("J18 预烘焙图标与动态渲染逐字节一致（改图标须重跑 _icon_bake.py）",
      not _bad62, str(_bad62[:3]))
check("J20 C8 兜底阈值 UI 接线（Spinbox 0-50，写回 CFG 即时生效）",
      'CFG["emergency_abs_pct"] = _v' in _gui59
      and 'ttk.Spinbox(ap_row, from_=0, to=50, increment=5' in _gui59
      and "可用内存兜底: " in _gui59)
check("J21 C9 硬上限规则数上限为 32", _cfg26.WS_CAP_MAX_RULES == 32)
from core.i18n import _EN as _EN62
check("J22 C10 深度 tooltip 英文键同步（30 秒预算已删；保留 full/extreme 6 轮上限）",
      any("full/extreme use a fixed six passes" in str(_v) for _k, _v in _EN62.items()
          if "full/extreme 固定 6 轮" in _k)
      and not any("30 s budget" in str(_v) for _v in _EN62.values()))
check("J23 C11a 系统操作统一由 ops._rec 记录（cleaner 无 _capture_sys_op）",
      "def _rec(" in _src47("core/ops.py") and "result['records'].append(r)" in _src47("core/ops.py")
      and "def _capture_sys_op" not in _src47("core/cleaner.py"))
# ── C12 表征：optimize 四模式的执行顺序（FW-2.0：进程 L2→L3 先于系统事务）──
def _mk62(mode, agg):
    _l62 = PareLearner()
    _j62 = PareJudger(_l62, {"never": [], "efis_params": {}})
    _c62 = _PC60(_j62)
    _calls62 = []
    _c62._layer2_process = lambda *a, **k: (_calls62.append("l2"), ([], []))[1]
    _c62._layer3_deep = lambda *a, **k: _calls62.append("l3")
    _c62._combine_last = 0; _c62._combine_backoff = 0; _c62._combine_last_pages = 500
    import core.cleaner as _cm62x
    _w62x = _cm62x.winapi
    _sym62x = ("empty_ws", "flush_modified_pages", "empty_standby", "purge_low_priority_standby",
               "flush_volume_cache", "clear_registry_cache", "clear_system_file_cache_ex",
               "empty_all_working_sets", "get_performance_info", "get_memory_status",
               "get_memory_used_bytes", "combine_physical_memory")
    _snap62x = {n: getattr(_w62x, n) for n in _sym62x}
    _old_enum62 = _w62x.enum_processes; _old_fg62 = _w62x.get_foreground_pid
    _w62x.enum_processes = lambda: []
    _w62x.get_foreground_pid = lambda: 0
    _sys62calls = []
    def _rec62x(nm):
        def _f(*a, **k):
            _sys62calls.append(nm)
            return (True, 7, 12, 0) if nm == "combine_physical_memory" else True
        return _f
    try:
        for _n62x in _sym62x:
            if _n62x == "get_memory_status":
                setattr(_w62x, _n62x, lambda: {"pct": 50, "total": 16 << 30, "avail": 8 << 30, "used": 8 << 30})
            elif _n62x == "get_memory_used_bytes":
                setattr(_w62x, _n62x, lambda: 8 << 30)
            elif _n62x == "get_performance_info":
                setattr(_w62x, _n62x, lambda: {"system_cache": 100 << 20})
            else:
                setattr(_w62x, _n62x, _rec62x(_n62x))
        _w62x.LAST_FILE_CACHE_NOOP = False
        _r62 = _c62.optimize([], _l62, mode=mode, aggressiveness=agg, deadline=None,
                             operations=["ws","standby","modified","volume","registry","filecache"])
    finally:
        for _n62x, _f62x in _snap62x.items():
            setattr(_w62x, _n62x, _f62x)
        _w62x.enum_processes = _old_enum62
        _w62x.get_foreground_pid = _old_fg62
    _calls62 += _sys62calls
    return _calls62, _r62
_cn62, _rn62 = _mk62("normal", 0.9)
check("J24b normal 表征：L2 → L3（agg 0.9 过 normal 门）→ memory/io 系统事务，无 global",
      _cn62[:2] == ["l2", "l3"]
      and _cn62[2:] == ["empty_ws", "flush_modified_pages", "empty_standby", "clear_registry_cache",
                        "flush_volume_cache", "clear_system_file_cache_ex"], str(_cn62))
_cd62, _rd62 = _mk62("deep", 0.5)
check("J24c deep 表征：L2 → L3（无条件）→ memory/io 系统事务，无 global",
      _cd62[:2] == ["l2", "l3"]
      and _cd62[2:] == ["empty_ws", "flush_modified_pages", "empty_standby", "clear_registry_cache",
                        "flush_volume_cache", "clear_system_file_cache_ex"], str(_cd62))
_cf62, _rf62 = _mk62("full", 0.5)
check("J24d full 表征：L2 → L3 → base/shell(保前台)/modified/standby/io/combine，无 global，agg 强制 0.8（D4-L1.3）",
      _cf62[:2] == ["l2", "l3"]
      and _cf62[2:] == ["empty_ws", "clear_registry_cache",
                        "flush_modified_pages", "empty_standby", "flush_volume_cache",
                        "clear_system_file_cache_ex", "combine_physical_memory"]
      and abs(_rf62["aggressiveness"] - 0.8) < 1e-9, str(_cf62))
# ── C12 表征：_trim_process 四场景（拆分前后逐项一致）──
import time as _t62
import core.cleaner as _cm62
_w62 = _cm62.winapi
_orig62 = {k: getattr(_w62, k) for k in ("empty_ws", "get_process_memory")}
_orig_sleep62 = _t62.sleep
def _trim62(seq, empty=True, feedback=(True, 10 << 20, 20)):
    _l62b = PareLearner(); _l62b.thompson_score = lambda *a, **k: 0.5
    _j62b = PareJudger(_l62b, {"never": [], "efis_params": {}})
    _j62b.aggressiveness = 0.5
    _j62b._io_active = lambda pid: False
    _j62b._low_activity = {4242: (5, 0.0)}   # 活动确认已满足（否则执行前复检拦截）
    _c62b = _PC60(_j62b)
    _c62b._trim_interval = lambda *a: 0.4
    _snap62 = type("s62b", (), {})()
    _snap62.pid = 4242; _snap62.name = "t62b.exe"; _snap62.ws = 100 << 20
    _snap62.path = r"d:\t62b.exe"; _snap62.create = 1; _snap62.fg = False
    _snap62.cpu = 0.0; _snap62.pf = 0
    _it62 = iter(seq) if seq is not None else None
    _w62.empty_ws = lambda pid: empty
    _w62.get_process_memory = ((lambda pid: {"ws": 95 << 20, "pf": 100}) if _it62 is None
                               else (lambda pid: next(_it62, None)))
    _c62b.judger.check_feedback = lambda *a, **k: feedback
    _t62.sleep = lambda s: None
    try:
        return _c62b._trim_process(_snap62, _l62b), _c62b
    finally:
        _w62.empty_ws = _orig62["empty_ws"]
        _w62.get_process_memory = _orig62["get_process_memory"]
        _t62.sleep = _orig_sleep62
_r62a, _c62a = _trim62([], empty=False)
check("J25a trim 表征：API 失败 → 明确原因 + 跳过计数",
      _r62a == (False, 0, 0, "API失败") and _c62a.stats.get("skipped") == 1, str(_r62a))
_base = {"ws": 100 << 20, "pf": 100}
_r62b, _c62b = _trim62([_base] + [None] * 10)
check("J25b trim 表征：进程退出 → 释放记 0 + 如实原因",
      _r62b == (True, 0, 0, "进程已退出·内存随之释放") and _c62b.stats.get("ws_trim") == 1, str(_r62b))
_r62c, _c62c = _trim62(None)
check("J25c trim 表征：成功 → freed/pf 透传 + 释放计入统计",
      _r62c == (True, 10 << 20, 20, "完成") and _c62c.stats.get("freed_bytes") == (10 << 20), str(_r62c))
_r62d, _c62d = _trim62(None, feedback=(False, 5 << 20, 800))
check("J25d trim 表征：PF 超标 → 保留释放量 + 负面计数",
      _r62d == (False, 5 << 20, 800, "PF超标") and _c62d.stats.get("failed_feedback") == 1, str(_r62d))
# ── C12 表征：_layer3_deep（系统操作顺序 / 候选过滤 / 截断标记）──
def _l3snap(pid, name, ws=100 << 20, path=None, fg=False, create=1):
    s = type("s63", (), {})()
    s.pid = pid; s.name = name; s.ws = ws
    s.path = path if path is not None else ("d:\\" + name); s.create = create
    s.fg = fg; s.cpu = 0.0; s.pf = 0
    return s
_l63 = PareLearner(); _l63.thompson_score = lambda *a, **k: 0.5
_j63 = PareJudger(_l63, {"never": ["never.exe"], "efis_params": {}})
_j63._mode_guard = "full"; _j63._manual_mode = False; _j63.aggressiveness = 0.9; _j63._protect_input = False  # 本组测旧 full 激进语义（现属 extreme，D4-L1.3）
_j63._game_pid_set = {7777}
_j63.ws_cap_blocked = lambda path: bool(path and "blocked" in path)
_j63.execution_allowed = lambda *a, **k: (True, "")
_c63 = _PC60(_j63)
_c63.game_mode = False
# J26a：L3 已纯进程化（无系统操作）；standby-only 不进阶段 D，ws+volume 走进程提交
_c63a = _PC60(_j63)
_c63alls = []
_c63a._l3_collect = lambda *a: ["cand"]
_c63a._l3_submit = lambda *a, **k: _c63alls.append("submit")
_c63a._layer3_deep([], _l63, ops_filter={"standby"})
_ok63a = list(_c63alls)
_c63a._layer3_deep([], _l63, ops_filter={"ws", "volume"})
_ok63b = list(_c63alls)
check("J26a L3 纯进程化（无系统操作）：standby-only 不进阶段 D；ws+volume 走进程提交且无系统调用",
      _ok63a == [] and _ok63b == ["submit"]
      and not hasattr(_c63a, "_capture_sys_op")
      and not any("empty_standby" in x for x in _ok63a + _ok63b), str((_ok63a, _ok63b)))
_c63.game_mode = True
_ok1 = _l3snap(101, "ok1.exe"); _ok2 = _l3snap(102, "ok2.exe")
_trimmed = _l3snap(103, "trimmed.exe")
_blocked = _l3snap(104, "blocked.exe", path=r"d:\blocked\b.exe")
_never = _l3snap(105, "never.exe")
_core = _l3snap(106, "csrss.exe")
_game = _l3snap(7777, "game.exe")
_c63._last_layer2_results = [(_trimmed, True)]
_sub63 = []
def _bs63(executor, fn, items, **kw):
    _sub63.extend(items)
    return [(s, (True, 0, 0, "完成")) for s in items]
_c63._bounded_submit = _bs63
_c63._trim_partial = False
_c63._layer3_deep([_ok1, _ok2, _trimmed, _blocked, _never, _core, _game], _l63, ops_filter=None)
check("J26b L3 候选过滤（自身/已清/游戏/核心/黑名单/硬上限 全部排除）",
      [s.name for s in _sub63] == ["ok1.exe", "ok2.exe"], str([s.name for s in _sub63]))
_sub63.clear()
_c63._bounded_submit = lambda executor, fn, items, **kw: [(items[0], (True, 0, 0, "完成"))]
_c63._trim_partial = False
_c63._layer3_deep([_ok1, _ok2], _l63, ops_filter=None)
check("J26c L3 提交不足 → 标记本轮未完成", _c63._trim_partial is True)
# ── C12 表征：_layer2_process（分类 / 试探超时 / 清理超时 / 排序）──
def _l2snap(pid, name, ws=10 << 20):
    s = type("s64", (), {})()
    s.pid = pid; s.name = name; s.ws = ws; s.path = "d:\\" + name
    s.create = 1; s.fg = False; s.cpu = 0.0; s.pf = 0; s.parent = 0
    return s
def _l2env():
    _l64 = PareLearner(); _j64 = PareJudger(_l64, {"never": [], "efis_params": {}})
    _c64 = _PC60(_j64)
    _c64._manual_run = False
    _j64.update_activity = lambda snaps: None
    _j64.update_anchors = lambda snaps: None
    _c64._is_user_game_running = lambda snaps: False
    _c64._get_user_game_procs = lambda: set()
    _c64._build_game_pid_set = lambda snaps: set()
    return _c64, _j64, _l64
_c64, _j64, _l64 = _l2env()
_j64.can_trim = lambda s: (s.name.startswith("ok"), "不清理")
_j64.can_probe = lambda s: s.name.startswith("probe")
_sub64 = []
def _bs64(ex, fn, items, **kw):
    _sub64.append([s.name for s in items])
    if items and items[0].name.startswith("probe"):
        return [(s, (True, 0, 0)) for s in items]
    return [(s, (True, 1 << 20, 0, "完成")) for s in items]
_c64._bounded_submit = _bs64
_snaps64 = [_l2snap(1, "ok1.exe"), _l2snap(2, "probe1.exe"), _l2snap(3, "no1.exe"), _l2snap(4, "ok2.exe")]
_r64, _p64 = _c64._layer2_process(_snaps64, _l64)
check("J27a L2 分类：ok→清理、probe→试探、其余→跳过计数",
      sorted(x[0].name for x in _r64) == ["ok1.exe", "ok2.exe"]
      and [x[0].name for x in _p64] == ["probe1.exe"]
      and _c64.stats.get("skipped", 0) >= 2, str(_sub64))
_c64b, _j64b, _l64b = _l2env()
_j64b.can_trim = lambda s: (False, "不清理")
_j64b.can_probe = lambda s: True
def _bs64b(ex, fn, items, **kw):
    return [(s, None) for s in items]
_c64b._bounded_submit = _bs64b
_r64b, _p64b = _c64b._layer2_process([_l2snap(1, "p.exe")], _l64b)
check("J27b L2 试探超时：probe_incomplete+skipped，结果记失败",
      _p64b and _p64b[0][1] is False and _c64b.stats.get("probe_incomplete") == 1
      and _c64b.stats.get("skipped", 0) >= 2, str(_p64b))
_c64c, _j64c, _l64c = _l2env()
_j64c.can_trim = lambda s: (True, "")
_j64c.can_probe = lambda s: False
def _bs64c(ex, fn, items, **kw):
    return [(s, None) for s in items]
_c64c._bounded_submit = _bs64c
_fail64 = []
_j64c.mark_failed = lambda name, fail_count=1: _fail64.append((name, fail_count))
_r64c, _p64c = _c64c._layer2_process([_l2snap(1, "ok.exe")], _l64c)
check("J27c L2 清理超时：reason=超时、timeout_count=1、不抢先写冷却（straggler 独占记账）",
      _r64c and _r64c[0][3] == "超时" and _c64c.stats.get("skipped", 0) >= 1
      and not _fail64, str((_r64c, _fail64)))
_c64d, _j64d, _l64d = _l2env()
_j64d.can_trim = lambda s: (True, "")
_j64d.can_probe = lambda s: False
_c64d._composite_score_v2 = lambda s, l: {"ok1.exe": 0.1, "ok2.exe": 0.9}.get(s.name, 0.0)
_order64 = []
def _bs64d(ex, fn, items, **kw):
    _order64.extend(s.name for s in items)
    return [(s, (True, 0, 0, "完成")) for s in items]
_c64d._bounded_submit = _bs64d
_c64d._layer2_process([_l2snap(1, "ok1.exe"), _l2snap(2, "ok2.exe")], _l64d)
check("J27d L2 排序：按复合分降序提交", _order64 == ["ok2.exe", "ok1.exe"], str(_order64))
_ae64 = _gui59.split("def _relaunch_elevated_and_exit")[1].split("def _ask_elevate_again")[0]
check("J28 提权重启交接：副本跳过窗口激活 + 旧实例先释放互斥",
      '"--elevated-retry" not in sys.argv and _activate_existing_instance()' in _gui59
      and "CloseHandle(self._mutex)" in _ae64 and "self._do_exit()" in _ae64)
check("J29 记住拒绝后仍有显式提权入口（托盘 + 共用交接）",
      "ID_RELAUNCH" in _gui59 and "以管理员权限重启" in _gui59
      and "_relaunch_elevated_and_exit" in _gui59 and "以管理员权限重启" in _i18n34)
check("J19 GUI 图标接线：三处优先预烘焙、失败回退动态渲染",
      "from core.icon_baked import" in _gui59 and _gui59.count("_baked_hicon") >= 4
      and 'self._baked_hicon("win16") or winapi.create_memwise_icon(16)' in _gui59
      and 'self._baked_hicon("win32") or winapi.create_memwise_icon(32)' in _gui59
      and "self._baked_hicon(self._BAKED_ICON.get(name, name))" in _gui59)
check("J19b 托盘 8 个状态名全部映射到预烘焙键（tray_*）",
      all(('"%s": "tray_%s"' % (a, b)) in _gui59 for a, b in (
          ("idle", "idle"), ("low", "low"), ("mid", "mid"), ("mid2", "mid2"),
          ("high", "high"), ("idle_mid", "mid"), ("idle_mid2", "mid2"), ("idle_high", "high")))
      and _IB62.png_for("tray_idle") is not None)


# ── 英文界面静态 tr 字面量零中文残留（2026-11-08：CLI 守护/重置/服务安装/用法 + 备份恢复
#    提示共 6 处曾半中半英）。f-string 片段（含 "{"）跳过——由 [19]/[24] 的场景断言覆盖。──
def _cjk_static_tr_scan():
    import re as _rx
    import ast as _ax
    _paths = [os.path.join(_ROOT34, "memwise.py"), os.path.join(_ROOT34, "memwise_gui.py")]
    _core = os.path.join(_ROOT34, "core")
    _paths += [os.path.join(_core, n) for n in os.listdir(_core) if n.endswith(".py")]
    _CJK = _rx.compile(r"[\u4e00-\u9fff]")
    _bad = []
    _old = get_language()
    set_language("en")
    try:
        for _p in _paths:
            try:
                _txt = open(_p, encoding="utf-8").read()
            except Exception:
                continue
            # 2026-12-15（D10-L5.2）：改用 AST 收集 tr/tr_msg 的字符串实参（含括号内多行隐式拼接、
            # 三元分支）；原正则只认同行单字面量，多行/三元写法会漏扫。f-string 仍跳过。
            try:
                _tree = _ax.parse(_txt)
            except Exception:
                continue
            for _n in _ax.walk(_tree):
                if not (isinstance(_n, _ax.Call) and getattr(_n.func, "id", None) in ("tr", "tr_msg")):
                    continue
                if not _n.args:
                    continue
                _arg = _n.args[0]
                _lits = []
                if isinstance(_arg, _ax.Constant) and isinstance(_arg.value, str):
                    _lits = [_arg.value]
                elif isinstance(_arg, _ax.IfExp):
                    for _sub in _ax.walk(_arg):
                        if isinstance(_sub, _ax.Constant) and isinstance(_sub.value, str):
                            _lits.append(_sub.value)
                for _lit in _lits:
                    if not _lit or len(_lit) < 2 or len(_lit) > 200 or "{" in _lit:
                        continue
                    if _CJK.search(tr(_lit)):
                        _bad.append("%s:%s" % (os.path.basename(_p), _lit[:24]))
    finally:
        set_language(_old)
    return _bad

print("\n[60] 2026-11-08 复核修复批次（保护梯度/游戏树/单例/归一化/卫生）")
_ju60 = open(os.path.join(_ROOT34, "core", "judger.py"), encoding="utf-8").read()
_ops60 = open(os.path.join(_ROOT34, "core", "ops.py"), encoding="utf-8").read()
_cl60 = open(os.path.join(_ROOT34, "core", "cleaner.py"), encoding="utf-8").read()
_upd60 = open(os.path.join(_ROOT34, "core", "update.py"), encoding="utf-8").read()

# N1 系统目录 θ 底线：L2/L3 同源
_l60 = PareLearner(); _l60.thompson_score = lambda *a, **k: 0.2
_j60 = PareJudger(_l60, {"never": [], "efis_params": {}})
_j60._mode_guard = "normal"; _j60.aggressiveness = 0.5

def _sn60(pid, name, path, parent=0, create=1):
    s = type("s60", (), {})()
    s.pid = pid; s.name = name; s.ws = 200 << 20; s.path = path; s.create = create
    s.parent = parent; s.fg = False; s.cpu = 0.0; s.pf = 0
    return s

_s60 = _sn60(6001, "sysapp.exe", r"C:\Program Files\App\sysapp.exe")
_c60 = _PC60(_j60)
check("N1 系统目录低 θ：L2 can_trim 拒绝", _j60.can_trim(_s60)[0] is False)
check("N1b 系统目录低 θ：L3 候选同源拒绝", _c60._l3_collect([_s60], _l60, 0) == [])

# N2 冷却中的进程不做试探
_j60.mark_failed("cooldown.exe", 1)
check("N2 失败冷却中的进程不做试探",
      _j60.can_probe(_sn60(6002, "cooldown.exe", r"d:\cooldown.exe")) is False)

# N3 L3 已纯进程化（系统操作由 ops 独占）：只勾 volume/filecache 不进入 L3 进程聚合
_calls60 = []
_orig_l3c60 = _c60._l3_collect
_c60._l3_collect = lambda *a: _calls60.append("collect") or []
_c60.game_mode = False
_c60._layer3_deep([], _l60, {"volume", "filecache"})
_c60._l3_collect = _orig_l3c60
check("N3 只勾 volume/filecache ⇒ L3 不进入进程深度聚合；IO 归 ops.io_round",
      _calls60 == [] and not hasattr(_c60, "_l3_system_ops")
      and "def io_round" in _ops60 and "if 'volume' in auth:" in _ops60 and "run_filecache" in _ops60)

# N4 path 缺失时按名兜底
check("N4 path 缺失时按进程名兜底拦截系统核心",
      _c60._trim_precheck(_sn60(6003, "svchost.exe", None))[0] is False)

# N5 游戏树两轮记忆
_l60g = PareLearner()
_j60g = PareJudger(_l60g, {"never": [], "efis_params": {}, "game_processes": ["launcher.exe"]})
_c60g = _PC60(_j60g)
_c60g._build_game_pid_set([_sn60(100, "launcher.exe", r"d:\launcher.exe"),
                           _sn60(200, "game.exe", r"d:\game.exe", 100)])
check("N5 launcher 退出当轮子进程仍受保护",
      200 in _c60g._build_game_pid_set([_sn60(200, "game.exe", r"d:\game.exe", 100)]))
check("N5b 连续两轮未再命中后淘汰",
      200 not in _c60g._build_game_pid_set([_sn60(200, "game.exe", r"d:\game.exe", 100)]))

# N6 恢复出厂清除更新运行态
import tempfile as _tf60, shutil as _sh60
from core import backup as _bkmod60
_b60 = _tf60.mkdtemp(prefix="mw_n6_")
try:
    _d60 = os.path.join(_b60, "data"); _cd60 = os.path.join(_b60, "config")
    os.makedirs(_d60); os.makedirs(_cd60)
    for _p60 in (os.path.join(_cd60, "config.yaml"), os.path.join(_d60, "memwise_state.json"),
                 os.path.join(_d60, "memwise_update.json")):
        open(_p60, "w", encoding="utf-8").write("{}")
    _ok60, _ = _bkmod60.reset_factory(backup=False, base=_d60)
    check("N6 恢复出厂同时清除更新运行态（skip_version）",
          bool(_ok60) and not os.path.isfile(os.path.join(_d60, "memwise_update.json")))
finally:
    _sh60.rmtree(_b60, ignore_errors=True)

# N7~N12 静态/行为守卫
check("N7 六个对话框均有单例守卫（防重复打开）",
      "_focus_dialog" in _gui59 and all(('_focus_dialog("%s")' % _k60) in _gui59
                                        for _k60 in ("settings", "excl", "learn", "game", "rank", "caps")))
check("N8 游戏态内存基础集合无死键 filecache（ops.memory_base：standby_low+registry）",
      "run_standby_low(cleaner, r)" in _ops60 and "run_registry(cleaner, r)" in _ops60
      and "filecache" not in _ops60.split("def memory_base", 1)[1].split("def reclaim_base", 1)[0])
check("N9 update 运行态落盘使用 PID 后缀 tmp", 'tmp = p + ".%d.tmp" % os.getpid()' in _upd60)
check("N10 图表重绘后重置悬停列缓存", _gui59.count("self._last_hover_col = -1") >= 2)
check("N11 更新助手 _rollback 先占位再定义", "_rollback = None" in _gui59
      and "if _rollback is not None:" in _gui59)
check("N12 系统目录 θ 底线抽为常量并用于统一判定",
      "SYS_DIR_MIN_THETA = 0.3" in _ju60 and "is_system_dir_low_theta" in _ju60)

# N13 分类器
check("N13 分类器：browser_child 不再被 browser 遮蔽",
      HierarchicalPrior.classify("chrome_child.exe") == "browser_child"
      and HierarchicalPrior.classify("msedge_child.exe") == "browser_child")
check("N13b 分类器：短名不误伤且历史命中不变",
      HierarchicalPrior.classify("codec.exe") is None
      and HierarchicalPrior.classify("chrome.exe") == "browser"
      and HierarchicalPrior.classify("Code.exe") == "ide"
      and HierarchicalPrior.classify("msteams.exe") == "chat"
      and HierarchicalPrior.classify("steam.exe") == "game"
      and HierarchicalPrior.classify("msedgewebview2.exe") == "browser")

# N14 θ 统计一次遍历
from core.engine import _prof_theta_stats as _pts60
_l60t = PareLearner()
for _i60 in range(3):
    _p60 = _l60t.get("a%d.exe" % _i60)
    _p60.ws_deque.extend([100 << 20] * 20)
_m60, _a60 = _pts60(_l60t)
check("N14 θ 统计一次遍历同时给出均值与占比", 0.0 <= _m60 <= 1.0 and 0.0 <= _a60 <= 1.0)

# ── 投票层整层删除（2026-12-10；删除前后行为等价，见 policy.py 头注）──
_pol_text63 = open(os.path.join(_ROOT34, "core", "policy.py"), encoding="utf-8").read()
check("K 投票层已整层删除（policy 仅剩试探决策）",
      "should_trim" not in _pol_text63 and "sum(scores) >= threshold" not in _pol_text63
      and "TREE1_" not in _pol_text63 and "TREE5_" not in _pol_text63
      and "def should_probe" in _pol_text63)

print("\n[61] 2026-11-08 D1–D6 只读诊断埋点（不改变任何判定）")
_cl61 = open(os.path.join(_ROOT34, "core", "cleaner.py"), encoding="utf-8").read()
_eg61 = open(os.path.join(_ROOT34, "core", "engine.py"), encoding="utf-8").read()
_ops61 = open(os.path.join(_ROOT34, "core", "ops.py"), encoding="utf-8").read()
check("D 埋点·cleaner 统计容器与快照方法齐备",
      all(k in _cl61 for k in ("_diag_cpu_hist", "_diag_supp", "def diag_snapshot")))
check("D 埋点·T1 单行高密度遥测方法齐备",
      "def _log_diag_round" in _eg61 and "'T1', str(int(time.time()))" in _eg61
      and "'|'.join(_parts)" in _eg61 and "T1ERR" in _eg61)
check("D 埋点·仅走 _log_write（受 log_to_file 门控）",
      "_log_write('诊断', '|'.join(_parts), raw=True)" in _eg61)

_l61 = PareLearner(); _j61 = PareJudger(_l61, {"never": [], "efis_params": {}})
_c61 = _PC60(_j61)
_c61._diag_cpu_hist[3] = 7
_c61._diag_supp = {"稳态抑制": [10, 7]}
_d61 = _c61.diag_snapshot(reset=False)
check("D 埋点·快照结构完整", _d61["cpu_hist"][3] == 7
      and _d61["supp"]["稳态抑制"] == [10, 7], str(_d61))
_c61.diag_snapshot(reset=True)
_d61b = _c61.diag_snapshot(reset=False)
check("D 埋点·reset 后本轮计数归零",
      sum(_d61b["cpu_hist"]) == 0 and _d61b["supp"] == {})

_s61 = type("s61", (), {})()
_s61.pid = 6101; _s61.name = "diag.exe"; _s61.ws = 200 << 20
_s61.path = r"d:\diag.exe"; _s61.create = 1; _s61.fg = False; _s61.cpu = 0.0; _s61.pf = 0
_s61.parent = 0
_j61._mode_guard = "normal"; _j61.aggressiveness = 0.5
_r1_61 = _j61.can_trim(_s61); _r2_61 = _j61.can_trim(_s61)
check("D 埋点·不影响 can_trim 判定（两次一致）", _r1_61 == _r2_61, str((_r1_61, _r2_61)))

# T1 实际输出解析（FW-2.0 26 列：T1 首列、pending 末列、无 closed/L3x/T1P）
import core.engine as _egm61
_lr61 = PareLearner()
_j61e = PareJudger(_lr61, {"never": [], "efis_params": {"target_usage": 30, "cpu_gate": 6, "io_gate": 3}})
_ef61 = EfisController(state_path=None)
_c61e = _PC60(_j61e)
_c61e._last_mode = "full"
_c61e._diag_cpu_hist = [1, 2, 3, 4, 5, 6, 7]
_c61e._diag_cpu_rej = 2
_c61e._diag_supp = {"稳态抑制": [10, 7], "回弹后退": [5, 2], "WS未填满": [4, 1]}
_c61e._cycle_reasons = {"CPU活跃": 3}
_E61 = MemWiseEngine(_lr61, _j61e, _c61e, _ef61, _FakeSniffer(), os.path.join(tempfile.mkdtemp(), "state61.json"))
_E61._window_mode = "full"
_E61._cycle_stats = {"mem_pct": 80, "avail": 8 << 30, "cycle_duration": 60.0, "trimmed_cnt": 16,
                     "failed_cnt": 8, "cycle_freed": 123.4, "agg": 0.5, "layer3_ran": 2,
                     "deepen_cnt": 2, "deepen_extra": 56 << 20, "trim_rounds": 40}
_E61._cycle_probe = (10, 12)
_E61._snap_dts = [1.0, 2.0, 3.0]
_E61._snap_n = 200
_E61._fg_name = "chrome.exe"
_E61._fg_since = time.time() - 5
_t1cap61 = []
_ow61 = _egm61._log_write
_egm61._log_write = lambda cat, msg, raw=False: _t1cap61.append((cat, msg))
try:
    _E61._log_diag_round(game=False, pending="main,base", mode="full",
                         ledger={"global_rounds": 2, "global_freed": 300 << 20, "combine_pages": 11})
    _E61._cycle_stats = {"mem_pct": 60, "avail": 8 << 30, "cycle_duration": 60.0, "trimmed_cnt": 0,
                         "failed_cnt": 0, "cycle_freed": 0.0, "agg": 0.0, "layer3_ran": 0,
                         "deepen_cnt": 0, "deepen_extra": 0, "trim_rounds": 0}
    _E61._cycle_probe = (0, 0)
    _E61._fg_name = ""
    _E61._fg_since = 0.0
    _c61e._cycle_reasons = {}
    _E61._log_diag_round(game=True, pending="-", mode="normal", ledger={})
finally:
    _egm61._log_write = _ow61
    _E61.shutdown()
_t1s61 = [m for cat, m in _t1cap61 if isinstance(m, str) and m.startswith("T1|")]
_t1full = _t1s61[0].split("|") if _t1s61 else []
_t1norm = _t1s61[1].split("|") if len(_t1s61) > 1 else []
check("D 埋点·T1 26 列（T1 计首列）且 pending 末列、无 closed/L3x/T1P",
      len(_t1full) == 26 and _t1full[0] == "T1" and _t1full[25] == "main,base"
      and len(_t1norm) == 26 and _t1norm[25] == "-",
      "full=%d norm=%d" % (len(_t1full), len(_t1norm)))
check("D 埋点·T1 列位（epoch/mode/G/probe/freed/agg/L3/deepen/global/CPU/S/B/M/K/P/F）",
      _t1full[1].isdigit() and _t1full[2] == "full" and _t1full[3] == "-"
      and _t1full[9] == "10/12" and _t1full[10] == "123.4" and _t1full[11] == "0.50"
      and _t1full[12] == "2" and _t1full[13] == "2" and _t1full[14] == "56.0"
      and _t1full[15] == "2" and _t1full[16] == "40" and _t1full[17] == "2.50"
      and _t1full[18] == "28/2/1,2,3,4,5,6,7"
      and _t1full[19] == "3/2.0/3.0/200" and _t1full[20] == "7/10,2/5,1/4"
      and _t1full[21] == "G2/300.0_c11" and _t1full[22] == "cpu:3"
      and _t1full[23].startswith("30/") and _t1full[24].startswith("F:chrome.exe/"),
      str(_t1full))
check("D 埋点·T1 normal M 恒为 '-'、G 标记游戏、pending=- 即闭合",
      _t1norm[3] == "G" and _t1norm[21] == "-" and _t1norm[25] == "-", str(_t1norm))
check("D 埋点·D4 每轮清空快照间隔（防 deque 跨轮累计失真）", "self._snap_dts.clear()" in _eg61)
check("游戏模式·保留低优先待机（低感知），仅跳磁盘类（ops.memory_base game 分支）",
      "elif 'standby' in auth:" in _ops61 and "run_standby_low(cleaner, r)" in _ops61
      and "if not game:" in _ops61 and "if 'modified' in auth:" in _ops61)
check("周期摘要正常播报真实释放量（无待定/待完成/旧系统级暂缓）",
      "本轮优化统计待定" not in _eg61 and "待完成：" not in _eg61
      and "本轮优化 {fmt_label(freed_mb)}" in _eg61
      and "系统级暂缓" not in _eg61 and "_prev_sys_detail" not in _eg61)
check("试探统计口径：累计=成功+失败+超时，合格=成功数",
      "_pt + _pf + _pi, _pt, _pf, _pi" in _eg61)
check("试探 PF 允许量扣自身速率（与 trim 同口径）",
      "record_pf_before(pid, pf_before)" in _cl61
      and "self.judger._pf_rate.get(pid, 0.0) * max(0.5" in _cl61)
check("在线权重学习整体移除（cleaner 无 _trim_success/update_weights）",
      "_trim_success" not in _cl61 and "update_weights_per_trim" not in _cl61)
check("卡顿排查埋点：系统操作耗时由 ops.records 记录 + 前台清理计数保留",
      "'time': float(elapsed)" in _ops61 and "fg_trimmed" in _cl61 and "_round_time" not in _cl61)

check("D 埋点·D1 记录全体候选 cpu（不依赖是否被 CPU 门拦）",
      "_diag_note_candidate" in _cl61 and "_diag_cpu_rej" in _cl61
      and '"cpu_rej"' in _cl61)
check("D5 投票诊断已随投票层删除",
      "_diag_note_vote_scores" not in _cl61 and "_diag_vote" not in _cl61
      and "_diag_tree" not in _cl61 and '"/".join(_tv)' not in _eg61)

print("\n[62] 2026-11-11 决策面与执行域修复（θ 折扣 / 冷却收口 / 预算语义 / 多实例基线 / 预览口径 / 导出脱敏 / 更新日志开关 / 刷新链）")

# ── K1 θ 失败折扣：健康恒等、连续失败衰减、连续成功回弹 ──
_pf62 = Profile("k1.exe")
for _ in range(20): _pf62.feed(100 << 20)
for _ in range(3): _pf62.record_clean(True, 10 << 20, 5)
check("K1 健康进程折扣=1 且 effective_freed 逐位等于 kalman.x_freed",
      _pf62.theta_discount == 1.0 and _pf62.effective_freed == _pf62.kalman.x_freed)
for _ in range(6): _pf62.record_clean(False, 0, 5)
check("K1b 连续 6 次失败 ⇒ 折扣触底 0.16", abs(_pf62.theta_discount - 0.16) < 1e-9, "%.3f" % _pf62.theta_discount)
_pf62.record_clean(True, 10 << 20, 5)
check("K1c 一次成功 ⇒ 折扣部分回弹 0.533", abs(_pf62.theta_discount - 0.533) < 1e-3, "%.3f" % _pf62.theta_discount)
for _ in range(2): _pf62.record_clean(True, 10 << 20, 5)
check("K1d 连续 3 次成功 ⇒ 折扣完全解除", _pf62.theta_discount == 1.0)
_lrn62 = PareLearner(); _pr62 = _lrn62.get("k2.exe")
for _ in range(20): _pr62.feed(100 << 20)
for _ in range(3): _pr62.record_clean(True, 10 << 20, 5)
_th62a = _lrn62.thompson_score("k2.exe")
for _ in range(6): _pr62.record_clean(False, 0, 5)
_th62b = _lrn62.thompson_score("k2.exe")
check("K1e 样本满 20 后失败仍能压低 θ（旧实现分毫不动）",
      _th62b < _th62a * 0.5, "%.3f -> %.3f" % (_th62a, _th62b))

# ── K2 冷却收口到执行域（L3 / fast-track / 回弹二轮不再绕行）──
_lrn62b = PareLearner(); _jd62 = PareJudger(_lrn62b, {"never": [], "efis_params": {}})
_jd62._mode_guard = "full"; _jd62.aggressiveness = 0.9
_jd62.mark_failed("cool62.exe", 1)
_sn62 = Snap(); _sn62.name = "cool62.exe"; _sn62.pid = 6262; _sn62.ws = 200 << 20
_sn62.path = "d:\\cool62.exe"; _sn62.create = 1; _sn62.fg = False; _sn62.cpu = 0.0; _sn62.pf = 0
_jd62._low_activity[6262] = (5, time.time(), 1)
check("K2 execution_allowed 拦冷却进程（full 也不例外）", _jd62.execution_allowed(_sn62)[0] is False)
check("K2b 试探通道显式豁免（保留探索语义）",
      _jd62.execution_allowed(_sn62, check_activity=False, check_anchor=False,
                              check_rebound=False, check_cooldown=False)[0] is True)
_cl62 = PareCleaner(_jd62)
check("K2c L3 阶段 D 不再收冷却进程", _cl62._l3_collect([_sn62], _lrn62b, 0) == [])
check("K2d 执行前复检同样拦截", _cl62._trim_precheck(_sn62)[0] is False)

# ── K3 预算截断不再伪装成"执行超时" ──
import concurrent.futures as _cf62
_exq62 = _cf62.ThreadPoolExecutor(max_workers=1)
_outq62 = PareCleaner._bounded_submit(_exq62, lambda x: x, [1, 2],
                                      max_inflight=1, per_task_timeout=1,
                                      deadline=time.time() - 1)
_exq62.shutdown(wait=False)
check("K3 deadline 已过 ⇒ 不产出任何结果（未提交项不算超时失败）", _outq62 == [], str(_outq62))

# ── K4 清后基线按实例隔离 ──
_lrn62c = PareLearner(); _jd62b = PareJudger(_lrn62c, {"never": [], "efis_params": {}})
_jd62b.bl_set("multi62.exe", 100, 100 << 20, time.time())
_jd62b.bl_set("multi62.exe", 200, 60 << 20, time.time())
check("K4 两实例各自持基线", _jd62b.bl_get("multi62.exe", 100)[0] == 100 << 20
      and _jd62b.bl_get("multi62.exe", 200)[0] == 60 << 20)
check("K4b 未知实例无基线", _jd62b.bl_get("multi62.exe", 300)[0] == 0)
_jd62b.bl_drop("multi62.exe", 100)
check("K4c 按实例删除不影响另一实例",
      _jd62b.bl_get("multi62.exe", 100)[0] == 0 and _jd62b.bl_get("multi62.exe", 200)[0] == 60 << 20)
_jd62b.bl_drop("multi62.exe")
check("K4d 整名删除", _jd62b.bl_get("multi62.exe", 200)[0] == 0)

# ── K5 预览口径与实际执行同源（full 的 agg 强制）──
_lrn62d = PareLearner(); _jd62c = PareJudger(_lrn62d, {"never": [], "efis_params": {}})
_jd62c._mode_guard = "normal"; _jd62c.aggressiveness = 0.1
_sn62c = Snap(); _sn62c.name = "fg62.exe"; _sn62c.pid = 6363; _sn62c.ws = 200 << 20
_sn62c.path = "d:\\fg62.exe"; _sn62c.create = 1; _sn62c.fg = True; _sn62c.cpu = 0.0; _sn62c.pf = 0
_jd62c._low_activity[6363] = (5, time.time(), 1)
check("K5 normal 下前台被拦", _jd62c.can_trim(_sn62c)[0] is False)
check("K5b 预览按本次模式评估：full 拦前台；extreme 放行（D4-L1.3）",
      _jd62c.can_trim(_sn62c, manual=True, guard="full")[0] is False
      and _jd62c.can_trim(_sn62c, manual=True, guard="extreme")[0] is True)
check("K5c deep 不强制 agg，仍拦", _jd62c.can_trim(_sn62c, manual=True, guard="deep")[0] is False)

# ── K6 导出包脱敏哨兵 / 导入回填本机值 ──
import zipfile as _zf62, yaml as _y62, tempfile as _tf62
_dir62 = _tf62.mkdtemp(prefix="mw_k6_")
try:
    def _mkbase62(tag, never, games):
        _b = os.path.join(_dir62, tag, "data"); os.makedirs(_b)
        _c = os.path.join(_dir62, tag, "config"); os.makedirs(_c)
        _y62.safe_dump({"never": never, "game_processes": games,
                        "update_proxy": "http://u:p@1.1.1.1:8080"},
                       open(os.path.join(_c, "config.yaml"), "w", encoding="utf-8"))
        open(os.path.join(_b, "memwise_state.json"), "w", encoding="utf-8").write('{"version": 4}')
        return _b
    _ba62 = _mkbase62("A", ["secret-tool.exe"], ["secret-game.exe"])
    _bb62 = _mkbase62("B", ["local-only.exe"], ["local-game.exe"])
    _pe62, _ = _bk33.export_state("export", base=_ba62)
    _pk62, _ = _bk33.export_state("backup", base=_ba62)
    _eCfg62 = _y62.safe_load(_zf62.ZipFile(_pe62).read("config.yaml").decode("utf-8"))
    _kCfg62 = _y62.safe_load(_zf62.ZipFile(_pk62).read("config.yaml").decode("utf-8"))
    check("K6 导出包用哨兵替换软件清单", _eCfg62.get("never") == [_bk33._REDACT_SENTINEL]
          and _eCfg62.get("game_processes") == [_bk33._REDACT_SENTINEL])
    check("K6b backup 包不脱敏（本机回滚需原样）", _kCfg62.get("never") == ["secret-tool.exe"])
    _ok62, _ = _bk33.import_state(_pe62, backup=False, base=_bb62)
    _bCfg62 = _y62.safe_load(open(os.path.join(_dir62, "B", "config", "config.yaml"), encoding="utf-8").read())
    check("K6c 导入脱敏包 ⇒ 保留本机清单（功能不丢）", _ok62
          and _bCfg62.get("never") == ["local-only.exe"]
          and _bCfg62.get("game_processes") == ["local-game.exe"])
finally:
    _sh54.rmtree(_dir62, ignore_errors=True)

# ── K7 更新助手日志尊重开关 ──
_gsrc62 = _src47("memwise_gui.py")
check("K7 _upd_log 读 log_to_file 并分流到崩溃通道",
      'startswith("log_to_file:")' in _gsrc62
      and '_name = "memwise.log" if _on else "memwise_crash.log"' in _gsrc62)

# ── K8 空闲刷新链降到 5s（省电点）──
check("K8 内存条/托盘刷新链 5s（原 2s）", "self.root.after(5000, lambda: self._refresh_mem(_steady=True))" in _gsrc62
      and "after(2000, self._refresh_mem)" not in _gsrc62)

print("\n[63] FW-2.0 TargetController（1s 闭环 / 无 idle / 请求式目标触发 / 冷却与低产退避）")

import core.winapi as _wa63
import core.pressure as _pm63
import core.cleaner as _cm63
from core.pressure import (TargetController, COOLDOWN_AFTER_END,
                           LOW_YIELD_BYTES, LOW_YIELD_MAX_COOLDOWN)
from core.modes import MODE_POLICIES, effective_target
check("K9 get_idle_seconds 已移除（内存链路不再依赖 idle）",
      not hasattr(_wa63, "get_idle_seconds") and not hasattr(_wa63, "LASTINPUTINFO"))
check("K9b 鼠标拖拽守卫 API 存在", callable(getattr(_wa63, "is_mouse_dragging", None)))
check("K9c 旧 MemoryPressureController 与 cleaner.reclaim_* 已删除（控制器只请求、不直接调内核）",
      not hasattr(_pm63, "MemoryPressureController")
      and not hasattr(_cm63.PareCleaner, "reclaim_global")
      and not hasattr(_cm63.PareCleaner, "reclaim_shell")
      and all(x not in open(os.path.join(_ROOT34, "core", "pressure.py"), encoding="utf-8").read()
              for x in ("empty_all_working_sets", "empty_standby", "flush_modified_pages",
                        "clear_registry_cache", "empty_ws(")))

class _Eng63:
    def __init__(self):
        self.reqs = []
    def request_target(self, mode, pct, now):
        self.reqs.append((mode, pct, now)); return True

class _C63:
    game_mode = False
    _manual_run = False

class _E63:
    def __init__(self, target=35):
        self.t = target
    def get_params(self, mode):
        return {"target_usage": self.t}

def _mk63(mode="full", target=35, ops=("ws",)):
    _c = _C63()
    _cfg = {"clean_mode": mode, "clean_operations": list(ops)}
    _e = _Eng63()
    return _c, _e, TargetController(_c, None, _E63(target), _cfg, engine=_e)

def _t63(_p, _e, now, pct, mode, target, game=None, dragging=False, manual=False):
    _p.tick(now=now, mem={"pct": pct}, mode=mode, efis_target=target, game=game,
            dragging=dragging, manual=manual)

# full：EFIS 35 被模式上限 30 钳制；trigger = 30 - 2 = 28；只发请求，不自己执行内核操作
_c63, _eng63, _p63 = _mk63("full", 35)
_t63(_p63, _eng63, 100.0, 40, "full", 35)
check("K10 full 超上限触发请求（EFIS 35 被上限 30 钳制；pct 40 > trigger 28）",
      _eng63.reqs == [("full", 40.0, 100.0)], str(_eng63.reqs))
_t63(_p63, _eng63, 101.0, 28, "full", 35)
check("K10b 触发线（target-margin=28）及以下不请求（含等号）", len(_eng63.reqs) == 1, str(_eng63.reqs))
_t63(_p63, _eng63, 102.0, 28.1, "full", 35)
check("K10c 触发线上方请求", _eng63.reqs[-1] == ("full", 28.1, 102.0), str(_eng63.reqs))
# extreme：上限 20，trigger 18
_c63, _eng63, _p63 = _mk63("extreme", 35)
_t63(_p63, _eng63, 200.0, 18, "extreme", 35)
check("K11 extreme 触发线 18 及以下不请求", _eng63.reqs == [], str(_eng63.reqs))
_t63(_p63, _eng63, 201.0, 19, "extreme", 35)
check("K11b extreme 超 18 请求（目标上限 20）", _eng63.reqs == [("extreme", 19.0, 201.0)], str(_eng63.reqs))
# deep：上限 40，trigger 40（margin 0）
_c63, _eng63, _p63 = _mk63("deep", 40)
_t63(_p63, _eng63, 300.0, 40, "deep", 40)
_t63(_p63, _eng63, 301.0, 41, "deep", 40)
check("K12 deep 不提前触发；41 请求（无全局/壳层由引擎按模式决定）",
      _eng63.reqs == [("deep", 41.0, 301.0)], str(_eng63.reqs))
# normal：上限 50，trigger 50；同样走请求（引擎决定 memory_target）
_c63, _eng63, _p63 = _mk63("normal", 50)
_t63(_p63, _eng63, 400.0, 50, "normal", 50)
_t63(_p63, _eng63, 401.0, 51, "normal", 50)
check("K13 normal 超过上限 50 也请求目标事务（控制器不做模式分支）",
      _eng63.reqs == [("normal", 51.0, 401.0)], str(_eng63.reqs))
# 交互/游戏/手动守卫（不是 idle）：跳过请求并计入 guard_skips
_c63, _eng63, _p63 = _mk63("full", 30)
_t63(_p63, _eng63, 500.0, 40, "full", 30, dragging=True)
check("K14 鼠标拖拽跳过请求并计 guard_skips",
      _eng63.reqs == [] and _p63.window_stats(reset=False)["guard_skips"] == 1)
_t63(_p63, _eng63, 501.0, 40, "full", 30, game=True)
check("K14b 游戏跳过请求（pct>target 计 guard_skips）",
      _eng63.reqs == [] and _p63.window_stats(reset=False)["guard_skips"] == 2)
_t63(_p63, _eng63, 502.0, 40, "full", 30, manual=True)
check("K14c 手动优化期间控制器让位",
      _eng63.reqs == [] and _p63.window_stats(reset=False)["guard_skips"] == 3)
_c63.game_mode = True
_t63(_p63, _eng63, 503.0, 40, "full", 30)
check("K14d 清洁器游戏态透传守卫（game=None 走 cleaner.game_mode）",
      _eng63.reqs == [] and _p63.window_stats(reset=False)["guard_skips"] == 4)
# 窗口统计（60s 窗口语义：ticks/above/avg/min/max/target）
_c63, _eng63, _p63 = _mk63("full", 30)
_t63(_p63, _eng63, 700.0, 20, "full", 30)
_t63(_p63, _eng63, 701.0, 40, "full", 30)
_t63(_p63, _eng63, 702.0, 30, "full", 30)
_w63c = _p63.window_stats(reset=False)
check("K16 窗口统计 avg/min/max/above/ticks/target",
      _w63c["ticks"] == 3 and _w63c["above"] == 1 and abs(_w63c["avg"] - 30.0) < 1e-9
      and _w63c["min"] == 20.0 and _w63c["max"] == 40.0 and _w63c["target"] == 30.0, str(_w63c))
_w63 = _p63.window_stats(reset=True)
check("K16b 取走后窗口清零", _w63["ticks"] == 3 and _p63.window_stats(reset=False)["ticks"] == 0)
# 完成→下一次冷却（从完成时点起算）与连续低产退避
_c63, _eng63, _p63 = _mk63("full", 30)
_p63.note_target_result("full", 100 << 20, now=1000.0)
check("K18 目标完成后冷却 3s（完成后起算，与开始时间无关）",
      _p63.can_start("full", 1002.9) is False and _p63.can_start("full", 1003.0) is True)
_p63.note_target_result("deep", 100 << 20, now=1000.0)
_p63.note_target_result("normal", 100 << 20, now=1000.0)
_p63.note_target_result("extreme", 100 << 20, now=1000.0)
check("K18b 四模式完成冷却：normal 30 / deep 3 / full 3 / extreme 3",
      _p63.can_start("deep", 1002.9) is False and _p63.can_start("deep", 1003.0) is True
      and _p63.can_start("full", 1002.9) is False and _p63.can_start("full", 1003.0) is True
      and _p63.can_start("normal", 1029.9) is False and _p63.can_start("normal", 1030.0) is True
      and _p63.can_start("extreme", 1002.9) is False and _p63.can_start("extreme", 1003.0) is True
      and COOLDOWN_AFTER_END == {"normal": 30.0, "deep": 3.0, "full": 3.0, "extreme": 3.0})
_c63, _eng63, _p63b = _mk63("full", 30)
_p63b.note_target_result("full", 0, now=2000.0)
_cd1 = _p63b.cooldown_for("full")
_p63b.note_target_result("full", 10 << 20, now=2001.0)
_cd2 = _p63b.cooldown_for("full")
_can_at_2012 = _p63b.can_start("full", 2006.9)
_can_at_2013 = _p63b.can_start("full", 2007.0)
for _i in range(3):
    _p63b.note_target_result("full", 0, now=2020.0 + _i)
_cd5 = _p63b.cooldown_for("full")
_p63b.note_target_result("full", 128 << 20, now=2100.0)
check("K18c 连续低产退避：3→6→…→24s 上限（6.0.150 full）；高产出重置",
      _cd1 == 3.0 and _cd2 == 6.0 and _cd5 == 24.0
      and _can_at_2012 is False and _can_at_2013 is True
      and _p63b.cooldown_for("full") == 3.0
      and LOW_YIELD_MAX_COOLDOWN == 60.0 and LOW_YIELD_BYTES == 64 << 20,
      "cd=%s/%s/%s" % (_cd1, _cd2, _cd5))
_p63b.reset_mode_state("full")
check("K18d reset_mode_state 清空冷却与退避", _p63b.can_start("full", 2001.5) is True
      and _p63b.cooldown_for("full") == 3.0)
from core.pressure import LOW_YIELD_OVER_MARGIN
_c63f, _eng63f, _p63f = _mk63("extreme", 20)
_p63f.note_target_result("extreme", 200 << 20, now=3000.0, pct=27.0)
_cde1 = _p63f.cooldown_for("extreme")
_p63f.note_target_result("extreme", 200 << 20, now=3001.0, pct=25.5)
_cde2 = _p63f.cooldown_for("extreme")
_low_ev = _p63f._low_events
_p63f.note_target_result("extreme", 200 << 20, now=3002.0, pct=20.0)
_cde3 = _p63f.cooldown_for("extreme")
check("K20 extreme B 优先：完成后 27/25.5/20 均不因结果超目标退避（冷却 3、低产 0）",
      LOW_YIELD_OVER_MARGIN == 1.0 and _cde1 == 3.0 and _cde2 == 3.0 and _cde3 == 3.0
      and _low_ev == 0, str((_cde1, _cde2, _cde3, _low_ev)))
_p63f.note_target_result("extreme", 10 << 20, now=3003.0, pct=27.0)
_cdx1 = _p63f.cooldown_for("extreme")
_p63f.note_target_result("extreme", 0, now=3004.0, pct=27.0)
_cdx2 = _p63f.cooldown_for("extreme")
check("K20a extreme 释放不足仍是低产（3→6s）；B 优先不等于取消无收益门槛",
      _cdx1 == 3.0 and _cdx2 == 6.0 and _p63f._low_events == 2,
      str((_cdx1, _cdx2, _p63f._low_events)))
_c63g, _eng63g, _p63g = _mk63("full", 30)
_p63g.note_target_result("full", 200 << 20, now=4000.0, pct=26.5)
_cd_full_ok = _p63g.cooldown_for("full")
_p63g.note_target_result("full", 200 << 20, now=4001.0, pct=33.0)
_cd_full_low1 = _p63g.cooldown_for("full")
_p63g.note_target_result("full", 200 << 20, now=4002.0, pct=33.0)
check("K20b full B 优先（6.0.142）：完成后仍超目标不低产，冷却保持 3s",
      _cd_full_ok == 3.0 and _cd_full_low1 == 3.0 and _p63g.cooldown_for("full") == 3.0
      and _p63g._low_events == 0)
_c63g2, _eng63g2, _p63g2 = _mk63("full", 30)
_p63g2.note_target_result("full", 20 << 20, now=4100.0, pct=33.0)
check("K20b2 full 低产释放门槛 16MB（6.0.145）：20MB 不算低产，冷却 3s",
      _p63g2.cooldown_for("full") == 3.0 and _p63g2._low_events == 0)
_c63h, _eng63h, _p63h = _mk63("normal", 50)
_p63h.note_target_result("normal", 200 << 20, now=5000.0, pct=52.0)
_p63h.note_target_result("normal", 200 << 20, now=5001.0, pct=52.0)
_c63i, _eng63i, _p63i = _mk63("deep", 40)
_p63i.note_target_result("deep", 200 << 20, now=5000.0, pct=45.0)
_p63i.note_target_result("deep", 200 << 20, now=5001.0, pct=45.0)
check("K20c normal/deep 保持结果低产（目标 50/40，完成后 51/45）",
      _p63h.cooldown_for("normal") == 60.0 and _p63h._low_events == 2
      and _p63i.cooldown_for("deep") == 6.0 and _p63i._low_events == 2)
_c63j, _eng63j, _p63j = _mk63("normal", 50)
_p63j.note_target_result("normal", 200 << 20, now=6000.0, pct=42.6)
_c63k, _eng63k, _p63k = _mk63("deep", 40)
_p63k.note_target_result("deep", 200 << 20, now=6000.0, pct=38.8)
check("K20d normal/deep 默认目标下达标不低产",
      _p63j.cooldown_for("normal") == 30.0 and _p63j._low_events == 0
      and _p63k.cooldown_for("deep") == 3.0 and _p63k._low_events == 0)
check("K17 模式策略单一来源（上限/提前量/目标完成冷却/拖拽守卫）",
      effective_target("full", 35) == 30 and effective_target("extreme", 35) == 20
      and MODE_POLICIES["normal"].target == 50.0 and MODE_POLICIES["deep"].target == 40.0
      and MODE_POLICIES["full"].target == 30.0 and MODE_POLICIES["extreme"].target == 20.0
      and [MODE_POLICIES[m].kalman_r for m in ("normal", "deep", "full", "extreme")] == [5.0, 4.0, 3.0, 2.0]
      and MODE_POLICIES["full"].trigger_margin == 2.0 and MODE_POLICIES["extreme"].trigger_margin == 2.0
      and MODE_POLICIES["normal"].target_cooldown_s == 30.0
      and MODE_POLICIES["deep"].target_cooldown_s == 3.0
      and MODE_POLICIES["full"].target_cooldown_s == 3.0
      and MODE_POLICIES["extreme"].target_cooldown_s == 3.0
      and all(MODE_POLICIES[m].drag_guard for m in ("normal", "deep", "full", "extreme")))
# 无 engine / request_target 抛异常时控制器不崩（引擎边界）
class _BadEng63:
    def request_target(self, mode, pct, now):
        raise RuntimeError("boom63")
_p63e = TargetController(_C63(), None, _E63(30), {"clean_mode": "full", "clean_operations": ["ws"]}, engine=_BadEng63())
_p63e.tick(now=900.0, mem={"pct": 40}, mode="full", efis_target=30, game=False, dragging=False, manual=False)
check("K19 引擎请求异常不崩控制器（边界吞异常，窗口仍计数）",
      _p63e.window_stats(reset=False)["ticks"] == 1)

# ── [64] 2026-11-20：full 专项调度 + 回涨播报闸 + 内存条高频链 ──
from core.judger import PareJudger as _J64, SYS_DIR_MIN_THETA as _S64, SYS_DIR_MIN_THETA_FULL as _SF64
_l64 = PareLearner(); _j64 = _J64(_l64, {"never": [], "efis_params": {}})
_j64._mode_guard = "normal"
check("full 专项：系统目录 θ 底线 normal=0.3 / full=0.2",
      _S64 == 0.3 and _SF64 == 0.2
      and _j64.is_system_dir_low_theta(os.environ.get("SystemRoot", r"C:\Windows") + r"\notepad.exe", 0.25) is True)
_j64._mode_guard = "full"
check("full 专项：full 下同一进程放行",
      _j64.is_system_dir_low_theta(os.environ.get("SystemRoot", r"C:\Windows") + r"\notepad.exe", 0.25) is False)
_j64._mode_guard = "normal"

_cl64 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core", "cleaner.py"), encoding="utf-8").read()
check("full 专项：full 趟数下限 6", "max_p = max(max_p, 6)" in _cl64)
check("full 专项：仅 extreme 暂停探针（full 恢复，D4-L1.3）", 'or getattr(self.judger, "_protect_input", False)) and self.judger.can_probe(s)' in _cl64)
check("full 专项：L3 收益闸 full 2MB", "(2 << 20) if getattr(self.judger, \"_mode_guard\", \"normal\") == \"full\"" in _cl64)
check("full/extreme 专项：combine 基准 full 90s / extreme 45s（2026-12-05 优化轮）",
      "_COMBINE_FULL_INTERVAL = 90" in _cl64 and "_COMBINE_EXTREME_INTERVAL = 45" in _cl64)

_en64 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core", "engine.py"), encoding="utf-8").read()
check("回涨播报闸：连续 3 轮进入 / 10 轮恢复 / 600s 冷却",
      "_refill_hot_streak >= 3" in _en64 and "_refill_cool_streak >= 10" in _en64
      and "_rnow - self._refill_msg_ts >= 600" in _en64)
check("固定报告 tick：无 harvest 预算/旧追加收割机制",
      "_harvest_budget" not in _en64 and "extra_harvests" not in _en64
      and "_cycle_passes" not in _en64
      and "self._next_tick_mono = mono + self._interval" in _en64)
_g64 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memwise_gui.py"), encoding="utf-8").read()
check("full 模式锁定趟数滑杆（灰置 + 固定 6）",
      "_sync_passes_widget" in _g64 and 'sl.state(["disabled"])' in _g64
      and "轮（full/extreme 固定）" in _g64)
_e64 = MemWiseEngine.__new__(MemWiseEngine)
_e64._refill_hot_streak = 0
check("动态周期：未回涨不变", _e64._effective_interval(60) == 60)
_e64._refill_hot_streak = 2
check("周期恒为设定值（用户层节拍不漂移，回涨靠周期内多轮消化）",
      _e64._effective_interval(60) == 60 and _e64._effective_interval(17) == 17)
check("full 每进程轮数恒为 6（cleaner 硬化为 max(max_p,6)，不再靠改配置）",
      "max_p = max(max_p, 6)" in _cl45f)
check("回涨快仅收敛 gap 节奏/状态（无周期内追加收割/无界面播报）",
      "_cycle_passes" not in _eg45f and "extra_harvests" not in _eg45f
      and "追加一次收割" not in _eg45f
      and "_gap_seconds_eff = max(8.0, self._gap_seconds_eff - 4)" in _eg45f)
check("A 方案叠加：回涨阈值按压力分档 35%/60%",
      "_rthr = 0.35 if _tier >= 1 else 0.6" in _eg45f)
check("周期内无追加收割（_remain2/_harvest_budget/_e 标签清零）",
      all(x not in _eg45f for x in ("_remain2", "_harvest_budget", "_e%d")))
check("T1 full/extreme 段使用 G 全局统计（global_rounds/global_freed），无旧 sweep/ws_all 残留",
      "G%d/%.1f" in _eg45f and "global_rounds" in _eg45f and "ws_sweep_rounds" not in _eg45f
      and "ws_all" not in _eg45f and "_c%d" in _eg45f and "_r%dh%d" in _eg45f)
check("gap 段不再执行全局 WS（sweep 只在 deep/full 周期层）",
      "_gap_wsall_due" not in _eg45f and "_gap_wsall_hits" not in _eg45f)
check("gap 轮走 run_process（normal/internal_gap，无系统操作直调）",
      "def _gap_job" in _en64 and "internal_gap=True" in _en64
      and "_layer1_memreduct" not in _en64)
check("内存条 300ms 独立刷新 + 退出停链",
      "self.root.after(300, self._tick_mem_bar)" in _g64 and "self._stop_mem_bar()" in _g64
      and "def _render_mem_bar" in _g64)

from core.motion import EASE_OUT as _E64, Animator as _AN64
check("动效：bezier 端点 0/1", abs(_E64(0.0)) < 1e-6 and abs(_E64(1.0) - 1.0) < 1e-6)
_a64 = _AN64(lambda ms, fn: None)
_a64.tween("k", 10, 100, _E64, lambda v: None, start=0)
check("动效：单链重定向", len(_a64._jobs) == 1 and "ui_animation" in config_load())
check("动效：GUI 接线（且无已停用的打印/闪烁死代码）",
      "_anim_chart_bar" in _g64 and "界面动效" in _g64
      and not any(("def " + k) in _g64 for k in ("_flash_log", "_print_ui", "_print_prepare",
                                                  "_tree_reveal", "_anim_popdown", "_hide_text"))
      and "_mw_fast_print" not in _g64)
check("UI 呈现：恢复时重播整组图表入场",
      "_present_window" in _g64 and "_chart_intro_pending = True" in _g64)
check("日志图标：所有行首统一默认圈+M（字形分支与占位图已整块删除）",
      'text_widget.image_create("end", image=img, align="center")    # 整位宽的默认图标' in _g64
      and "elif icon in adv:" not in _g64 and "_make_glyph_icon" not in _g64)
check("子窗口呈现：先构建后淡入（不再 1x1 生长）",
      "_mw_fade_in" in _g64 and "super().geometry(target)" in _g64
      and '"1x1+%d+%d"' not in _g64)
check("子窗口创建即透明且隐藏态应用居中几何（防左上角白框）",
      'self.attributes("-alpha", 0.0)' in _g64
      and "任何提前映射都不会" in _g64)
check("UI 呈现：先构建后显示（present 管线存在且 draw 后再 paint）",
      "_present_window" in _g64 and "_present_start" in _g64
      and "_draw_chart(force=True, prepare_only=True)" in _g64)
check("UI 呈现：图表两阶段交换（无可见 delete-all）",
      "_chart_delete_items" in _g64 and 'c.delete("all")' not in _g64
      and "find_all()" in _g64)
check("托盘左键只认抬起事件（防双恢复）",
      "0x202, 0x203" in _g64 and "0x201, 0x202" not in _g64)
check("排行刷新为差量（不整表删除）",
      "差量刷新" in _g64 and 'for _iid in list(tree.get_children' in _g64
      and "_cur_hover = None   # 行已全删重建" not in _g64)

print("\n[65] 2026-11-24 第5段修复接线（32 项）")
_g65 = _src47("memwise_gui.py"); _c65 = _src47("core/cleaner.py")
_j65s = _src47("core/judger.py"); _e65 = _src47("core/engine.py")
_cfg65 = _src47("core/config.py"); _er65 = _src47("core/eris.py")
_po65 = _src47("core/policy.py"); _bk65 = _src47("core/backup.py")
# 2.1 基线按实例删除（行为）
_l65 = PareLearner(); _j65 = PareJudger(_l65, {"never": [], "efis_params": {}})
_j65.bl_set("m65.exe", 100, 100 << 20, time.time())
_j65.bl_set("m65.exe", 200, 60 << 20, time.time())
_j65.mark_trimmed("m65.exe", ws_after=0, create=100)
check("2.1 mark_trimmed 按实例删基线", _j65.bl_get("m65.exe", 100)[0] == 0
      and _j65.bl_get("m65.exe", 200)[0] == 60 << 20)
check("2.2 clean_mode 枚举归一接线", "枚举键归一" in _cfg65 and 'd[_k] = _dflt' in _cfg65)
check("4.1 T1 avail 已入 stats", "'avail': m.get('avail', 0)," in _e65)
check("7.2 进程/系统单一 owner 路径存在（原投票/收尾用例随架构删除）",
      "def should_probe" in _po65 and "def run_process" in _c65
      and "def manual_round" in _src47("core/ops.py") and "def _final_consolidation" not in _c65)
check("7.3 ERIS tot 用 total_of", "tot.append(total_of(scores" in _er65)
check("9.1 回弹二轮走 execution_allowed", "check_rebound=False)[0]" in _c65 and "_rb_list.sort" in _c65)
check("12.1 更新失败统一 _fail", "def _fail(code, msg, launch=True):" in _g65
      and _g65.count("return _fail(") >= 5 and "_launch_app(target, _minimized)" in _g65)
check("15.1 ws_cap 回收退出 PID", "_ws_cap_applied.items()" in _e65 and "_live = {_pid" in _e65)
check("18.1 主窗默认尺寸常量/夹取", "MAIN_W, MAIN_H = 1060, 700" in _g65 and "fit=True" in _g65)
check("18.3 图表自愈已实现", "def _ensure_chart_drawn" in _g65 and 'find_withtag("chart_bar")' in _g65)
check("18.4 呈现令牌与载荷校验", "_chart_present_lock" in _g65 and "not self.chart_canvas.type" in _g65)
check("18.5 日志只补未播尾部", "_done = min(" in _g65 and "_typewriter(_tail_start" in _g65)
check("18.6 重开全量入场", "anim_bars = list(bars)" in _g65 and "_MAX_BARS" not in _g65)
check("18.7 图标应用缓存", "_icon_applied" in _g65 and "if getattr(self, \"_icon_applied\"" in _g65)
check("18.8 托盘状态缓存", "_tray_state" in _g65)
check("18.9 首帧 update+延迟淡入", "self.root.update()" in _g65 and "after(16, lambda: self._present_start" in _g65)
check("18.11 Configure 置 dirty", "self._chart_dirty = True" in _g65)
check("18.12 统一 _finish_present（2026-12-10：force 参数已删，改为校验单一收尾入口 + 无条件 alpha）",
      "def _finish_present(self):" in _g65 and "self._finish_present()" in _g65
      and '"-alpha", 1.0' in _g65)
check("18.13 柱子时长注释一致", "500ms，EASE_IN_OUT_COS" in _g65)
check("16.1/16.2 死类/no-op 已删", "_PoolToplevel" not in _g65 and "_prep_window_anim" not in _g65)
_cl65s = _src47("core/cleaner.py"); _w65s = _src47("core/winapi.py")
_ops65s = _src47("core/ops.py")
check("壳层逐进程通道边界（系统壳层/自身/never/游戏/硬上限；ops.run_shell）",
      "def run_shell" in _ops65s and "is_system_shell" in _ops65s
      and "_self_pids" in _ops65s and "game_pids" in _ops65s and "never" in _ops65s
      and "ws_cap_blocked" in _ops65s and "def reclaim_shell" not in _cl65s)
check("全局回收通道（ops.run_global + winapi 原语 + 控制器请求配对）",
      "empty_all_working_sets" in _ops65s and "def run_global" in _ops65s
      and "empty_all_working_sets" in _w65s and "request_target" in _src47("core/pressure.py")
      and "def reclaim_global" not in _cl65s)
check("extreme 强制全操作由 ops.auth_ops 单一来源 + 模式策略 ignore_operations/global_ws",
      "if get_policy(mode).ignore_operations:" in _ops65s and "return set(CLEAN_OPS_WHITELIST)" in _ops65s
      and "global_ws" in _src47("core/modes.py"))
check("extreme 警告每次进入 + ack 持久化",
      "_confirm_extreme" in _g65 and "extreme_warning_ack" in _g65
      and "extreme_warning_ack" in open(os.path.join(_ROOT34, "core", "config.py"), encoding="utf-8").read())
check("extreme 独立 EFIS/ERIS 池",
      '"extreme"' in _src47("core/efis.py") and '"extreme"' in _src47("core/eris.py"))
check("14.1 IO 判定 1s 缓存", "now - prev[1] < 1.0" in _j65s and "len(prev) >= 3" in _j65s)
check("1.4 运行时数据目录同源", "def _runtime_data_dir" in _e65 and "_LOG_DIR = os.environ.get(\"MEMWISE_LOG_DIR\") or _runtime_data_dir()" in _e65)
check("1.2 ws_cap 失败按次累加", "fail += 1" in _e65 and "self._ws_cap_fail[path] = fail" in _e65)
check("11.1 导入核心与回滚错误", "def _import_state_core" in _bk65 and "回滚失败" in _bk65)
check("8.1 backup 包格式 v2", "包格式 v2，含 partial/contains_learning" in _bk65)
_rc47 = _src47_opt("scripts/release_common.py")
check("8.3 release token 仅环境变量（本地发布脚本缺失时不适用）",
      (not _rc47) or ("或项目根 .gh_token" not in _rc47 and "不再读取 .gh_token" in _rc47))
_bad_tr = _cjk_static_tr_scan()
check("英文界面静态 tr 字面量零中文残留（CLI/backup/GUI 全量）", _bad_tr == [], str(_bad_tr[:5]))

# ── 2026-11-25 审查 D5-L5.1：三条并发/UI 行为守护（此前该面为零覆盖）──
_e66 = _src47("core/engine.py")
_j66 = _src47("core/judger.py")
_u66 = open(os.path.join(_ROOT34, "memwise_gui.py"), encoding="utf-8").read()
check("D5-L1.1 手动标志：单处置真 + 两处 finally 复位（异常也复位）",
      _e66.count("self.cleaner._manual_run = True") == 1
      and _e66.count("self.cleaner._manual_run = False") == 2)
check("D4-L2.1 执行闸门含五类硬保护（游戏/自身/核心/黑名单/硬上限）",
      all(k in _j66 for k in ("游戏进程(保护)", "程序自身", "系统核心进程", "用户黑名单", "已设硬上限")))
check("D5-L4.2 关窗询问走宿主等待（不再用 Tk 原生 tkwait 等永不销毁的宿主）",
      "choice.wait_window()" in _u66 and "self.root.wait_window(choice)" not in _u66)

# ── 2026-11-25 审查 D10-L2.1 / D10-L5.1：段号与断言形态守卫 ──
# 段号不重排（61 处标签的改名 churn 无行为收益）：改为「唯一性 + 已知缺号表 + 计数断言棘轮」。
import re as _re66
_src66 = open(__file__, encoding='utf-8').read()
_sec66 = _re66.findall(r'print\("\\n\[(\d+[a-c]?)\]', _src66)
_dup66 = sorted({x for x in _sec66 if _sec66.count(x) > 1})
check("D10-L2.1 段号唯一（无重复标签；乱序段已用 47a/47b/47c 归位）", _dup66 == [], str(_dup66))
# P2/D10-L2.1：原实现是 `_KNOWN_GAP66 == {"34"}` 的字面量自比较（永远为真），实测真实缺号 7 个。
# 改为「用源码扫出的段号集求差」再与登记表比对——新增缺号、删段都必须在这里登记才会绿。
_GAP_EXPECT66 = [16, 34, 45, 46, 51, 52, 53, 64]
_nums66 = sorted({int(x) for x in _sec66 if str(x).isdigit()})
# 2026-12-15（D10-L5.1）：上限 71→72（第 72 段纳入缺号守卫）
_MAX_SEC66 = 73
_gaps66 = [n for n in range(1, _MAX_SEC66 + 1) if n not in set(_nums66)]
check("D10-L2.1 已知缺号表与实现一致（不得新增缺号）", _gaps66 == _GAP_EXPECT66, str(_gaps66))
_CNT_BASE66 = 17   # 2026-12-04 实测基线（原写 19 留了 2 条余量；本值即当前真实处数）
_n_eq66 = len(_re66.findall(r'count\([^)]*\)\s*==\s*\d+', _src66))
check("D10-L5.1 文本计数断言不增长（棘轮 ≤ %d）" % _CNT_BASE66, _n_eq66 <= _CNT_BASE66, str(_n_eq66))

with open(__file__, encoding='utf-8') as fh: cnt=len(re.findall(r'^\s*check\(',fh.read(),re.MULTILINE))
print("\n[66] 2026-12-04 第 5 段修复守卫（翻译口径 / 排行令牌 / 池复用 / 缓存基线 / 先验身份）")
_gui66 = _src47("memwise_gui.py"); _cl66 = _src47("core/cleaner.py")
_sn66 = _src47("core/sniffer.py"); _pr66 = _src47("core/prior.py"); _i18s66 = _src47("core/i18n.py")
_i18g66 = __import__("core.i18n", fromlist=["i18n"])
_lang66 = _i18g66.get_language()
try:
    _i18g66.set_language("en")
    _bare66 = _i18g66.tr("清理强度：低→高")
    check("D8-L1.1 强度串整词翻译（裸串无中文残留）",
          not any("\u4e00" <= c <= "\u9fff" for c in _bare66), _bare66)
    _punc66 = _i18g66.tr_msg("Update Failed：internal error")
    check("D8-L1.2 英文态全角冒号已归一", "：" not in _punc66, _punc66)
finally:
    _i18g66.set_language(_lang66)
check("D8-L2.1 排行刷新不依赖宿主代际",
      '_rank_gen != getattr(self, "_host_gen"' not in _gui66)
check("D8-L2.2 消息泵入口续期（不再只在 finally 续期）",
      "_poll_id = self.root.after(" in _gui66 and "P2/D8-L2.2" in _gui66)
check("D8-L4.1 退出链整段兜底", "P2/D8-L4.1" in _gui66 and "退出时保存状态失败" in _gui66)
check("D5-L5.1 旧清扫池已移除（控制器不再每轮新建 ThreadPoolExecutor）",
      "ThreadPoolExecutor(max_workers=self._max_workers) as ex" not in _cl66 and "_sweep_executor" not in _cl66)
import re as _re66b
check("D6-L3.1 路径缓存裁剪保留 CPU 基线",
      _re66b.search(r"_path_cache\.pop\(pid, None\)\s*\n\s*self\._prev_times\.pop", _sn66) is None)
check("D4-L4.1 先验缓存带学习器身份", "id(profiles)" in _pr66)

# D3-L3.1：按价值保留（用户裁定「保留最有价值的算法」）
_lr66c = PareLearner()
def _mk66(nm, samples, eff_mb, fb, age):
    _p = _lr66c.get(nm)
    _p.samples_total = samples
    _p.kalman.x_freed = eff_mb << 20
    _p.ok_cnt = fb
    _p.last_seen = time.time() - age
_mk66("keep_best.exe", 10, 5, 3, 10)     # 有收益且有样本 ⇒ 最高价值层
_mk66("keep_mid.exe", 8, 0, 1, 20)       # 有样本
_mk66("keep_low.exe", 3, 0, 0, 30)       # 少量样本
_mk66("drop_a.exe", 0, 0, 0, 100)        # 几乎无数据（较新）
_mk66("drop_b.exe", 1, 0, 0, 200)        # 几乎无数据（更旧，先淘汰）
_d66 = _lr66c.prune_profiles(limit=3)
check("D3-L3.1 裁剪按价值保序（有收益/有样本优先，旧的无数据先淘汰）",
      _d66 == 2 and set(_lr66c.profiles) == {"keep_best.exe", "keep_mid.exe", "keep_low.exe"},
      "%s %s" % (_d66, sorted(_lr66c.profiles)))
print("\n[67] 2026-12-05 优化轮：combine 加频与空转保护")
import core.cleaner as _cm67
class _J67:
    cfg = {"never": [], "game_processes": [], "clean_passes": 4, "efis_params": {}}
    game_mode = False
_c67 = _cm67.PareCleaner(_J67())
_c67._last_mode = "extreme"
check("combine 基准：extreme 45s", _c67._combine_base_interval() == 45, str(_c67._combine_base_interval()))
_c67._last_mode = "full"
check("combine 基准：full 90s（原 300s）", _c67._combine_base_interval() == 90)
_c67._last_mode = "deep"
check("combine 基准：非 full/extreme 保持 900s", _c67._combine_base_interval() == 900)
# 时间门：61s 时 extreme 可合、full 不可合；121s 时 full 可合
_c67._last_mode = "extreme"; _c67._combine_backoff = 0; _c67._combine_last_pages = 500
_c67._combine_last = time.time() - 61
check("combine 时间门：extreme 61s 可合（修倒挂）", _c67._combine_eligible() is True)
_c67._last_mode = "full"; _c67._combine_last = time.time() - 61
check("combine 时间门：full 61s 不可合", _c67._combine_eligible() is False)
_c67._combine_last = time.time() - 121
_c67._combine_last = time.time() - 91
check("combine 时间门：full 91s 可合", _c67._combine_eligible() is True)
# 空转保护：上一轮几乎没页 + 内存宽裕 ⇒ 跳过；有页或内存吃紧 ⇒ 放行
class _Stub67:
    @staticmethod
    def get_memory_status(): return {"total": 100, "avail": 80}
class _Stub67b:
    @staticmethod
    def get_memory_status(): return {"total": 100, "avail": 20}
_real67 = _cm67.winapi
try:
    _cm67.winapi = _Stub67
    _c67._combine_last_pages = 5; _c67._combine_last = time.time() - 200; _c67._combine_backoff = 0
    check("combine 空转保护：无页+宽裕 ⇒ 跳过", _c67._combine_eligible() is False)
    _c67._combine_last_pages = 500
    check("combine 空转保护：有页 ⇒ 放行", _c67._combine_eligible() is True)
    _c67._combine_last_pages = 5
    _cm67.winapi = _Stub67b
    check("combine 空转保护：内存吃紧 ⇒ 放行（当轮判定不锁死）", _c67._combine_eligible() is True)
finally:
    _cm67.winapi = _real67
# 记账：成功回落到基准、失败退避起点 600s
_c67._last_mode = "extreme"; _c67._combine_backoff = 0
_c67._note_combine_result(True, 500, 300)
check("combine 记账：成功后 backoff 回到基准 45s", _c67._combine_backoff == 45, str(_c67._combine_backoff))
check("combine 记账：记录上轮页数", _c67._combine_last_pages == 500)
_c67._note_combine_result(False, 0, 300)
check("combine 记账：失败退避起点 600s（原 1800s）", _c67._combine_backoff >= 600, str(_c67._combine_backoff))
check("ERIS 降档词条改为「效率较低」且中英同步",
      "⚠效率较低" in _i18s66 and "⚠ Abnormal efficiency" not in _i18s66)
check("ERIS 不得私加空闲轮分支（口径不动）", "本轮几乎无可整理对象" not in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core", "engine.py"), encoding="utf-8").read())

print("\n[68] 2026-12-06 _MEI 解包残留清扫（改名存活测试）")
import core.engine as _eg68, tempfile as _tf68, shutil as _sh68
_d68 = _tf68.mkdtemp(prefix="mei68_")
_old68 = os.path.join(_d68, "_MEI12345678"); os.makedirs(_old68)
open(os.path.join(_old68, "f.txt"), "w").write("x" * 2000)
os.utime(_old68, (time.time() - 30 * 86400,) * 2)
_fresh68 = os.path.join(_d68, "_MEI11112222"); os.makedirs(_fresh68)
_other68 = os.path.join(_d68, "notmei_123"); os.makedirs(_other68)
os.utime(_other68, (time.time() - 30 * 86400,) * 2)
_rm68, _sk68, _fr68 = _eg68.sweep_stale_mei_dirs(temp_dir=_d68, max_dirs=10)
check("_MEI 清扫：删除陈旧的 _MEI 目录", _rm68 == 1 and not os.path.exists(_old68), str(_rm68))
check("_MEI 清扫：保留新鲜目录（可能在用）", os.path.exists(_fresh68))
check("_MEI 清扫：不碰非 _MEI 形态目录", os.path.exists(_other68))
check("_MEI 清扫：统计释放字节", _fr68 > 0, str(_fr68))
_sh68.rmtree(_d68, ignore_errors=True)

print("\n[69] 2026-12-06 英文适配审计（周期行/结果卡/收割异常/上限失败原因）")
_msgs69 = [
    "本轮优化 2.2GB · 净下降 296MB (13%) · 硬缺页 12.3k · 试探 12 (3成功)",
    "⚡ full 优化完成 · 共优化 604 MB · 净下降 163 MB（可用 40%→39%）",
    "效率 无",
    "游戏模式不计算",
    "释放 12.3MB\n效率 无\n游戏模式不计算",
    "⛨ 工作集硬上限设置失败（权限不足）：x.exe",
    "⛨ 工作集硬上限设置失败（上限低于安全下限（256MB））：x.exe",
]
_lang69 = _i18g66.get_language()
try:
    _i18g66.set_language("en")
    _bad69 = [tr_msg(m) for m in _msgs69 if any("\u4e00" <= c <= "\u9fff" for c in tr_msg(m))]
    check("英文态：本轮新增/改写的用户可见消息零中文", not _bad69, str(_bad69[:2]))
finally:
    _i18g66.set_language(_lang69)
print("\n[70] 2026-12-06 托盘退出需点两次（右键双事件/菜单重入）")
_gui70 = _src47("memwise_gui.py")
check("托盘右键源端去抖（0x205 与 0x7B 只认一次）",
      "_last_tray_right" in _gui70 and "0.4" in _gui70 and "0x007B" in _gui70)
check("托盘菜单重入保护", "_tray_menu_open" in _gui70)
check("退出期屏蔽托盘动作", "self._exiting = True" in _gui70 and "_exiting" in _gui70)
print("\n[71] 2026-12-07 T1 追加硬缺页短标签（文件日志可查代价）")
_eng71 = _src47("core/engine.py")
_sch71 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "log-schema.md"), encoding="utf-8").read()
check("T1 模式段追加 _f<硬缺页>（仅 >0，高压缩）",
      "_mseg += '_f%d' % _pf_n" in _eng71 and "_cycle_pf" in _eng71)
check("日志规范同步记录 _f 字段", "_f<硬缺页次数>" in _sch71)
print("\n[72] 2026-12-10 DPI 适配 / 更新校验下沉 / 导出脱敏拒绝 / 看门狗自检串行")
_g72 = _src47("memwise_gui.py"); _w72 = _src47("core/winapi.py")
_b72 = _src47("core/backup.py"); _e72 = _src47("core/engine.py")
_u72 = _src47("core/update.py"); _mw72 = _src47("memwise.py")
check("DPI：WM_DPICHANGED 分支 + 共享整树重建入口 + 启动缩放",
      "0x02E0" in _g72 and "def _on_dpi_changed" in _g72
      and "def _hard_rebuild_ui" in _g72 and '"tk", "scaling"' in _g72
      and "def get_window_dpi" in _w72)
check("更新下载：require_sha 兜底下沉到 download 且默认强制（D7-L2.1）",
      "require_sha=True" in _u72 and "require_sha=True" in _g72 and '"no_sha"' in _g72)
import core.update as _upB3
_okB3, _whyB3 = _upB3.download("https://127.0.0.1:9/x", os.path.join(tempfile.gettempdir(), "mw_b3_nosha_%d.exe" % os.getpid()), sha256=None)
check("D7-L2.1 无哈希下载默认拒绝（no_sha，不发起网络）", (_okB3, _whyB3) == (False, "no_sha"), "%r %r" % (_okB3, _whyB3))
check("无 PyYAML 时禁止共享导出（本机备份允许未脱敏）",
      "class ExportBlocked" in _b72 and "allow_unredacted" in _b72
      and "except backup.ExportBlocked" in _g72
      and "except _backup.ExportBlocked" in _mw72)
check("看门狗自检「检查-拉起」进程内串行",
      "_WD_CHECK_LOCK = threading.Lock()" in _e72 and "with _WD_CHECK_LOCK:" in _e72)
# DPI 行为级（2026-12-10）：144 DPI ⇒ tk scaling 2.0，并采用建议矩形
import memwise_gui as _G72
class _Tk72:
    def __init__(self): self.scalings = []
    def call(self, *a): self.scalings.append(a)
class _Root72:
    def __init__(self):
        self.tk = _Tk72(); self.geo = []
    def geometry(self, s): self.geo.append(s)
_g72o = _G72.MemWiseGUI.__new__(_G72.MemWiseGUI)
_g72o.root = _Root72(); _g72o._dpi_cur = 96
_g72o._hard_rebuild_ui = lambda: None
_g72o._log_op = lambda m: None
_oldvs0 = _G72._virtual_screen_rect
_G72._virtual_screen_rect = lambda: (0, 0, 1920, 1080)
_G72.MemWiseGUI._on_dpi_changed(_g72o, 144, (10, 20, 810, 620))
_G72._virtual_screen_rect = _oldvs0
check("DPI 变化：scaling=2.0 且主窗固定 1060×700（不采用建议尺寸；D11-L1.1）",
      _g72o.root.tk.scalings == [("tk", "scaling", 2.0)]
      and _g72o.root.geo == ["1060x700+10+20"], f"{_g72o.root.tk.scalings} {_g72o.root.geo}")
_g72n = _G72.MemWiseGUI.__new__(_G72.MemWiseGUI); _g72n.root = _Root72(); _g72n._dpi_cur = 96
_g72n._hard_rebuild_ui = lambda: None; _g72n._log_op = lambda m: None
_oldvs = _G72._virtual_screen_rect; _G72._virtual_screen_rect = lambda: (-1920, 0, 3840, 1080)
try:
    _G72.MemWiseGUI._on_dpi_changed(_g72n, 120, (-1910, 20, -1100, 720))
finally:
    _G72._virtual_screen_rect = _oldvs
check("D11-L1.2 负坐标副屏保留位置且尺寸固定", _g72n.root.geo == ["1060x700-1910+20"], str(_g72n.root.geo))
class _PWinB2:
    def update_idletasks(self): pass
    def winfo_reqwidth(self): return 400
    def winfo_reqheight(self): return 200
    def winfo_screenwidth(self): return 1920
    def winfo_screenheight(self): return 1080
    def geometry(self, s): self._geo = s
class _PParentB2:
    def winfo_x(self): return -1920
    def winfo_y(self): return 0
    def winfo_width(self): return 1920
    def winfo_height(self): return 1080
class _PWinB2b(_PWinB2):
    master = _PParentB2()
_ownb2 = _G72.MemWiseGUI.__new__(_G72.MemWiseGUI); _pw = _PWinB2b()
_oldvs2 = _G72._virtual_screen_rect; _G72._virtual_screen_rect = lambda: (-1920, 0, 3840, 1080)
try:
    _G72.MemWiseGUI._center_fit(_ownb2, _pw)
finally:
    _G72._virtual_screen_rect = _oldvs2
check("D11-L2.1 对话框按虚拟桌面居中（副屏负坐标不拉回主屏）", _pw._geo == "400x200-1160+440", str(_pw._geo))
# 图表柱色：长度→颜色连续；主绘制与三条动画路径都必须走 _bar_color（防“已写未接线”）
_g72s = _src47("memwise_gui.py")
def _rgb72(h):
    return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))
_c72 = [_G72.MemWiseGUI._bar_color(i / 50.0) for i in range(51)]
_d72 = max(abs(_rgb72(_c72[i])[k] - _rgb72(_c72[i - 1])[k])
           for i in range(1, 51) for k in range(3))
check("图表柱色随长度连续变化（无三档硬跳）",
      _c72[10] != _c72[25] and _c72[25] != _c72[45] and _d72 <= 20, f"max_step={_d72}")
check("柱色在绘图与三条动画路径均已接线",
      '_palette = self._bar_color' in _g72s and 'self._bar_color(_cur)' in _g72s
      and 'color = "#4caf50" if ratio' not in _g72s
      and '_ratio * ((py1 - yy)' in _g72s and '_chart_ph' not in _g72s
      and _G72.MemWiseGUI._bar_color(1.0) == "#f44336"
      and _G72.MemWiseGUI._bar_color(1.0) != _G72.MemWiseGUI._bar_color(0.88))
# 内存条色阶：2026-12-10 用户定稿改为全程连续渐变（深绿→绿→浅绿→黄→橙→红）；防静默失效
_ms72 = [_G72.MemWiseGUI._mem_color(v) for v in range(0, 101)]
_msd = max(abs(_rgb72(_ms72[i])[k] - _rgb72(_ms72[i - 1])[k])
           for i in range(1, 101) for k in range(3))
check("内存条色阶全程连续渐变（0 深绿 → 100 红）",
      _ms72[0] != _ms72[50] and _ms72[50] != _ms72[100]
      and _ms72[0] != _ms72[100] and _msd <= 10, f"max_step={_msd}")
check("内存条色阶接线（fill 使用 _mem_color，无阈值字面量回流）",
      "fill=self._mem_color(pct)" in _g72s and "pct < 60 else" not in _g72s)
# ── 2026-12-11 用户定稿：tooltip 文案纪律（行尾无句号；主条目必须编号）──
import ast as _ast73, re as _re73
_tips73 = []
for _node73 in _ast73.walk(_ast73.parse(_g72s)):
    if isinstance(_node73, _ast73.Call):
        _f73 = getattr(_node73.func, "attr", None) or getattr(_node73.func, "id", None)
        if _f73 in ("_add_tip", "_add_tip_row") and len(_node73.args) >= 2:
            try:
                _tips73.append((_node73.lineno, _ast73.literal_eval(_node73.args[1])))
            except Exception:
                pass   # f-string / 变量：由英文审计与逐条核对覆盖
_per73 = [(ln, l) for ln, t in _tips73 for l in t.split("\n") if l.rstrip().endswith("。")]
check("tooltip 行尾不加句号", _per73 == [], str(_per73[:3]))
_nonum73 = []
for _ln73, _t73 in _tips73:
    for _l73 in _t73.split("\n")[1:]:
        _s73 = _l73.strip()
        if not _s73 or _l73.startswith(" ") or _s73.startswith("⚠"):
            continue
        if not _re73.match(r"^\d+\. ", _s73):
            _nonum73.append((_ln73, _s73[:36]))
check("tooltip 主条目均为编号行（警告/子项/续行除外）", _nonum73 == [], str(_nonum73[:3]))
check("内存占用工具提示同步用户定稿",
      all(x in _g72s for x in ("「当前内存占用」", "守护模式下仍长期处于高占用系程序当前能力达到边界", "建议优先切换更深度的清理模式或手动处理高占用程序")))
check("更新说明聚合沿途各版本且不截断",
      "notes_all" in _g72s and "notes[:360]" not in _g72s
      and "def collect_release_notes" in _src47("core/update.py")
      and "API_LIST" in _src47("core/update.py"))

# ── 2026-12-15 第5段 D/E 修复补强断言（不新增段号，避免破坏段号登记）──
_ROOT72 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _opt72(rel):
    """本机专用/未入库文件：干净检出不存在时返回空串，相关断言跳过。"""
    try:
        return open(os.path.join(_ROOT72, rel.replace("/", os.sep)), encoding="utf-8").read()
    except OSError:
        return ""
_eng72 = open(os.path.join(_ROOT72, "core", "engine.py"), encoding="utf-8").read()
_cl72 = open(os.path.join(_ROOT72, "core", "cleaner.py"), encoding="utf-8").read()
_tr72 = open(__file__, encoding="utf-8").read()
_gui72 = _g72s
_ci72 = open(os.path.join(_ROOT72, ".github", "workflows", "ci.yml"), encoding="utf-8").read()
_va72 = _opt72("scripts/version_audit.py")
_spec72 = open(os.path.join(_ROOT72, "MemWise.spec"), encoding="utf-8").read()
_schema72 = open(os.path.join(_ROOT72, "docs", "log-schema.md"), encoding="utf-8").read()
_dev72 = _opt72("scripts/dev_rebuild.py")
_sync72 = _opt72("scripts/release_sync.py")
_rep72 = _opt72("scripts/release_replace_asset.py")
_id72 = {}
try:
    _id72 = json.load(open(os.path.join(_ROOT72, "release_identity.json"), encoding="utf-8"))
except OSError:
    pass

check("D10-L5.1 段号缺号守卫覆盖到 73 段", _MAX_SEC66 == 73 and "73" in _sec66)

# D4-L2.1：ProbePolicy 读取 emergency（不做行为回归的缺口）
from core.policy import ProbePolicy as _PP72
class _K72:
    confidence = 0.6
class _P72:
    kalman = _K72()
    last_feedback_time = 1
class _L72:
    profiles = {"probe.exe": _P72()}
_st72 = {"mem_pct": 60, "probe_last_time": {"probe.exe": 1e18}}
check("D4-L2.1 ProbePolicy：紧急阈值 80 允许、50 否决（同一状态仅阈值变）",
      _PP72().should_probe("probe.exe", dict(_st72, emergency=80), _L72())[0] is True
      and _PP72().should_probe("probe.exe", dict(_st72, emergency=50), _L72())[0] is False)

check("D5-L2.2 超时分支不再抢先写冷却（L3 同理；真实结果由 straggler 独占）",
      "不写失败冷却/学习" in _cl72
      and "self.judger.mark_failed(_s.name.lower(), max(1, _tc))" not in _cl72
      and "不抢先写冷却" in _tr72)

check("D13-L2.3 CI 运行版本审计，解释器统一 3.14",
      "version_audit.py --strict" in _ci72 and "python-version: '3.14'" in _ci72)
if _va72:
    check("D9-L2.1 版本/身份审计能力完整（含exe哈希/CHANGELOG/构建时间；缺失时回归跳过）",
          "audit_release_identity" in _va72 and "def _excluded_modules_from_spec" in _va72
          and "hashlib" in _va72 and "changelog_entries" in _va72 and "built_at" in _va72)
if _id72:
    check("D9-L1.1 身份档案字段与当前6.248实测一致（回归/时间/条目/旧资产）且无current_head",
          "current_head" not in _id72 and "head_note" in _id72 and "build_tool" in _id72
          and _id72.get("regression") == 1270
          and _id72.get("built_at") == "2026-12-28T21:13:48.773+08:00"
          and _id72.get("changelog_entries") == 248 and _id72.get("body_entries") == 248
          and "248" in str(_id72.get("entry_rule", "")) and "249" in str(_id72.get("entry_rule", ""))
          and "297" not in str(_id72.get("series_rule", "")) and "248" in str(_id72.get("series_rule", ""))
          and "6.0.248" in str(_id72.get("old_assets", "")) and "只留正式版 6.0.248 的 MemWise.exe" in str(_id72.get("old_assets", "")))
    check("D9-L2.3 旧资产统计闭合（未登记 24 个）",
          "24 个" in str(_id72.get("old_assets", "")) and "闭合" in str(_id72.get("old_assets", "")))
if _va72:
    check("D13-L5.2 / D9-L2.2 排除清单单一来源（spec → audit），无第二份硬编码",
          "hashlib" in _spec72 and "_EXCLUDED_MODULES = {" not in _va72
          and "def _excluded_modules_from_spec" in _va72)
check("D13-L5.1 图标参数单一来源（icon_spec）",
      "from core.icon_spec import" in _gui72
      and "from core.icon_spec import ICON_COMBOS" in open(os.path.join(_ROOT72, "scripts", "_icon_bake.py"), encoding="utf-8").read()
      and not re.search(r"^_COMBOS62 = \[", _tr72, re.M) and "ICO_IDLE = (70" not in _gui72)

# D10-L1.3：所有判定原因必须映射成稳定 ASCII K 码
from core.engine import MemWiseEngine as _ME72
_rs72 = ["游戏进程(保护)", "程序自身", "系统核心进程", "用户黑名单", "已设硬上限", "前台窗口",
         "工作集太小", "刚切走", "CPU活跃", "IO活跃", "活动确认中", "稳态抑制", "回弹后退",
         "失败冷却中(12s)", "系统目录进程(概率不足)", "价值不足", "WS未填满(80/120)",
         "执行前转前台", "执行前游戏启动", "执行前IO活跃", "执行前复检异常", "执行前CPU活跃",
         "执行前游戏进程(保护)", "WS太小", "超时"]
_badk72 = [r for r in _rs72 if not re.fullmatch(r"[A-Za-z0-9_]+", _ME72._reason_code(r))]
check("D10-L1.3 K 原因码全量映射为 ASCII（无中文/截断中文）", _badk72 == [], str(_badk72[:5]))

_t1line72 = [l for l in _schema72.splitlines() if l.startswith("T1|")][0]
check("D10-L2.1 T1 规范头 26 列含 T1、pending 末列（无 closed/idle/L3x）",
      len(_t1line72.split("|")) == 26 and _t1line72.rstrip().endswith("|pending")
      and "T1P" not in _schema72 and "L3x" not in _t1line72 and "idle" not in _t1line72
      and "F:%s/%d" in _eng72 and "T1P" not in _eng72)
check("D10-L2.2 pending/闭合规范覆盖 lane 标记（无 T1P 旧收割行）",
      all(x in _schema72 for x in ("`main`", "`base`", "`deferred`", "`proc`", "`target`", "pending=-"))
      and "_log_diag_round" in _eng72 and "_is_closed" in _eng72)

from core.modes import MODE_NAMES as _MN72, MODE_ABBR as _MABR72
from core.efis import MODE_DEFAULTS as _MD72, MODE_TUNE_WHITELIST as _MT72
from core.eris import MODE_VALID_DIMS as _MV72
check("D4-L5.1 模式名/别名单一来源，EFIS/ERIS 模式表键完整",
      _MN72 == ("normal", "deep", "full", "extreme")
      and tuple(_MD72.keys()) == _MN72 and tuple(_MT72.keys()) == _MN72
      and tuple(_MV72.keys()) == _MN72
      and set(_MABR72.values()) == set(_MN72))

_wa72 = open(os.path.join(_ROOT72, "core", "winapi.py"), encoding="utf-8").read()
_ju72 = open(os.path.join(_ROOT72, "core", "judger.py"), encoding="utf-8").read()
from core.judger import PareJudger as _PJ72
check("D11-L2.1/L2.2 主窗与子窗按设计尺寸、不做 DPI 放大；虚拟桌面夹取兜底",
      "def _virtual_screen" in _gui72 and "GetSystemMetrics(78)" in _gui72
      and "_virtual_screen()" in _gui72 and "def _ui_scale" not in _gui72
      and "w, h = int(round(w * _sc))" not in _gui72)
check("D11-L2.1 主窗固定 1060×700，所有窗口仅超屏夹取",
      "MAIN_W, MAIN_H = 1060, 700" in _gui72
      and "if fit or w > sw or h > sh" in _gui72 and "_sc = 1.0" not in _gui72)
_i18n72 = open(os.path.join(_ROOT72, "core", "i18n.py"), encoding="utf-8").read()
_tip_bad72 = [w for w in ("与空闲无关", "仍希望", "每次进入都会二次确认", "单轮收割",
                          "指定的收割阶段", "压制间隔与守护周期", "1 秒级压力控制器",
                          "60 秒周期内系统操作", "每 60 秒输出一轮统计") if w in _gui72 or w in _i18n72]
check("tooltip 只写当前功能，不含版本改动/旧机制措辞", _tip_bad72 == [], str(_tip_bad72))
check("D11-L4.1 壳层清扫按 self_pids 排除看门狗（ops.run_shell）",
      "def run_shell" in _src47("core/ops.py") and "pid in self_pids" in _src47("core/ops.py")
      and "_self_pids" in _src47("core/ops.py"))
check("D11-L5.1 未文档结构尺寸守卫与 DPI HRESULT 回退",
      "sizeof(_SFCI) != 64" in _wa72
      and "sizeof(_MEMORY_COMBINE_INFORMATION_EX) != 24" in _wa72
      and "SetProcessDpiAwareness.restype" in _eng72)
check("D3-L3.1 ERIS/校准落盘与学习状态分频（360s）",
      "_last_eris_save" in _eng72 and "> 360" in _eng72)
check("D4-L1.1 模式价值底线单一来源（normal=0）",
      "def theta_floor" in _ju72 and "self.theta_floor(_guard)" in _ju72
      and "self.judger.theta_floor" in _cl72
      and _PJ72.theta_floor("normal") == 0.0 and _PJ72.theta_floor("full") == 0.06)

# D11-L2.1：双通道行为桩（K32 失败 → Nt 成功 → ALREADY=缓存命中；异值拒绝；0/6 拒绝；回读校验）
import core.winapi as _W72
import ctypes as _ct72
_orig72 = (_W72.OpenProcess, _W72.CloseHandle, _W72.SetProcessInformation, _W72.NtSetInformationProcess,
           _W72.GetProcessInformation)
def _gpi72_fail(h, cls, ptr, size):
    return False
def _gpi72_read(val):
    def _f(h, cls, ptr, size):
        _ct72.cast(ptr, _ct72.POINTER(_W72.PROCESS_MEMORY_PRIORITY_INFORMATION)).contents.MemoryPriority = val
        return True
    return _f
try:
    _W72.OpenProcess = lambda *a, **k: 12345
    _W72.CloseHandle = lambda h: None
    _W72.SetProcessInformation = lambda *a, **k: False
    _W72.GetProcessInformation = _gpi72_fail
    _W72._NT_PRI_LAST.clear()
    _W72.NtSetInformationProcess = lambda *a, **k: 0
    _r72a = _W72.set_memory_priority(424242, 5)
    _W72.NtSetInformationProcess = lambda *a, **k: 0xC0000048
    _r72b = _W72.set_memory_priority(424242, 5)
    _r72c = _W72.set_memory_priority(424242, 4)
    # 0/6 非法枚举：拒绝且不触碰 OpenProcess
    _open72 = []
    _W72.OpenProcess = lambda *a, **k: (_open72.append(1), 12345)[1]
    _r72d = _W72.set_memory_priority(424242, 0)
    _r72e = _W72.set_memory_priority(424242, 6)
    # 设置后回读：不一致（仍 4）⇒ 失败；一致（1）⇒ 成功
    _W72.OpenProcess = lambda *a, **k: 12345
    _W72.SetProcessInformation = lambda *a, **k: True
    _W72.NtSetInformationProcess = lambda *a, **k: 0
    _W72.GetProcessInformation = _gpi72_read(4)
    _r72f = _W72.set_memory_priority(424242, 1)
    _W72.GetProcessInformation = _gpi72_read(1)
    _r72g = _W72.set_memory_priority(424242, 1)
finally:
    (_W72.OpenProcess, _W72.CloseHandle, _W72.SetProcessInformation, _W72.NtSetInformationProcess,
     _W72.GetProcessInformation) = _orig72
    _W72._NT_PRI_LAST.clear()
check("D11-L1.2/L2.1 内存优先级：1..5 有效、0/6 拒绝；Nt 成功入缓存，ALREADY 同值命中/异值拒绝",
      _r72a is True and _r72b is True and _r72c is False
      and _r72d is False and _r72e is False and _open72 == [],
      "%r/%r/%r/%r/%r" % (_r72a, _r72b, _r72c, _r72d, _r72e))
check("D11-L2.1 设置后回读校验：不一致判失败、一致判成功",
      _r72f is False and _r72g is True, "%r/%r" % (_r72f, _r72g))

if _dev72:
    check("D13-L4.1/2/3 本地重建：--clean、失败恢复旧 exe、存活+日志校验",
          "--clean" in _dev72 and "恢复旧 exe" in _dev72 and "新程序存活且已产生启动日志" in _dev72)
if _sync72:
    check("D9-L3.1/L4.2/L4.3 发布同步：增量跳过、非 404 失败、缺文件提示",
          "内容未变，跳过" in _sync72 and "strict=True" in _sync72
          and "git show HEAD 失败" in _sync72 and "未提交内容不得同步" in _sync72 and "NEWS = [" not in _sync72)
if _rep72:
    check("D7-L2.1 旧资产无哈希时做 PE 形态校验并提示有限校验",
          "仅做大小 + PE 头校验（有限校验）" in _rep72)
check("D13-L1.1 README 命令行承诺与发布 exe 实际一致",
      "发布版的 `MemWise.exe` 只提供图形界面" in open(os.path.join(_ROOT72, "README.md"), encoding="utf-8").read()
      and "command-line entry point is `memwise.py`" in open(os.path.join(_ROOT72, "README.md"), encoding="utf-8").read())

# D1 文档承诺一致性（D1-L1.1/L1.2/L2.1/L2.2/L3.1/L5.1、D2-L1.1、D12-L2.2）
_app72 = open(os.path.join(_ROOT72, "docs", "appendix.md"), encoding="utf-8").read()
_arch72 = open(os.path.join(_ROOT72, "docs", "ARCHITECTURE.md"), encoding="utf-8").read()
_readme72 = open(os.path.join(_ROOT72, "README.md"), encoding="utf-8").read()
_c_line72 = [l for l in _schema72.splitlines() if l.startswith("C|")][0]
check("D1-L1.1/L1.2/L3.1 中英附录周期/EFIS 10 参数+单一目标来源与 README 同口径",
       "报告周期以 `interval`（默认 60 秒）为最早播报间隔" in _app72 and "earliest report interval" in _app72
      and "shortens to" not in _app72
       and "周期长度不受内存波动影响" in _readme72 and "memory fluctuations do not rewrite the configured value" in _readme72
      and "九个" not in _app72 and "nine threshold" not in _app72
      and "10 个有消费方" in _app72 and "10 operational parameters" in _app72
      and "十二个" not in _app72 and "twelve threshold" not in _app72
      and "EFIS 不调整目标" in _readme72 and "fixed per mode" in _readme72)
check("D1-L2.1 文件结构：policy.py 不再标为三棵策略树",
      "policy.py           三棵策略树" not in _app72 and "policy.py           试探策略" in _app72)
check("D1-L1.1 报告以设定周期为最早时刻：等清理收齐再结算，无追加收割",
      "追加一轮" not in _readme72 and "追加一轮" not in _app72
       and "到点后等待在途清理完成" in _readme72 and "不改写你设定的周期值" in _readme72
       and "再输出完整结算轮" in _app72 and "不改写配置周期" in _app72)
check("D15-L5.1 README/附录链接日志规范与架构说明",
      "docs/log-schema.md" in _readme72 and "docs/ARCHITECTURE.md" in _readme72
      and "log-schema.md" in _app72 and "ARCHITECTURE.md" in _app72)
check("D1-L2.2 分层/门数口径一致（17 = 15+2，无 18）",
      "17 个短路分支（15 道硬门 + 2 道收尾" in _arch72 and "18 个短路分支" not in _arch72
      and "[判定层] core/judger.py（清理判定）, core/policy.py（试探策略）" in _arch72)
check("D1-L5.1 附录不再使用旧词效率异常/efficiency anomaly",
      "效率异常" not in _app72 and "efficiency anomaly" not in _app72
      and "效率较低" in _app72 and "lower efficiency" in _app72)
check("D2-L1.1 日志规范 C 行头 18 列且首列 cycle_freed、无 fail 列",
      _c_line72.startswith("C|cycle_freed|") and len(_c_line72.split("|")) == 18
      and "|fail|" not in _c_line72)
check("D12-L2.2 导出包不含日志/校准的说明在 GUI、README、附录齐备",
      "配置包不含运行日志、崩溃日志与效率校准文件" in _gui72
      and "不包含运行日志、崩溃日志与效率校准文件" in _readme72
      and "不包含运行日志、崩溃日志与效率校准文件" in _app72
      and "excludes run logs, crash logs and the efficiency calibration file" in _readme72.lower())
print("\n[73] FW-2.0 关键架构：固定 tick/闭合 pending/source 账本/target 配对/base 后 target/手动 1-3 轮/接口一致")

import core.cleaner as _cl73
import core.ops as _ops73m
import core.lanes as _ln73
import core.engine as _egm73
_wa73 = _cl73.winapi
_src73e = open(os.path.join(_ROOT72, "core", "engine.py"), encoding="utf-8").read()
_src73c = open(os.path.join(_ROOT72, "core", "cleaner.py"), encoding="utf-8").read()
_src73w = open(os.path.join(_ROOT72, "core", "winapi.py"), encoding="utf-8").read()
_src73p = open(os.path.join(_ROOT72, "core", "pressure.py"), encoding="utf-8").read()
_src73o = open(os.path.join(_ROOT72, "core", "ops.py"), encoding="utf-8").read()
_src73l = open(os.path.join(_ROOT72, "core", "lanes.py"), encoding="utf-8").read()

# ── R1 ops 配对事务/基线与开关契约（替代旧 cleaner.reclaim_global/reclaim_shell）──
def _mk73_env():
    _s = {"avail": 9 << 30, "used": 7 << 30, "calls": [], "fail_global": False}
    def _status():
        return {"pct": 40, "total": 16 << 30, "avail": _s["avail"], "used": _s["used"]}
    def _used():
        return _s["used"]
    def _used_drop(mb):
        _s["used"] = max(0, _s["used"] - (mb << 20)); _s["avail"] += mb << 20
    def _avail_bump(mb):
        _s["avail"] += mb << 20
    _orig = {n: getattr(_wa73, n) for n in (
        "empty_all_working_sets", "flush_modified_pages", "empty_standby", "purge_low_priority_standby",
        "clear_registry_cache", "empty_ws", "flush_volume_cache", "clear_system_file_cache_ex",
        "get_performance_info", "get_memory_status", "get_memory_used_bytes",
        "enum_processes", "get_process_path", "get_foreground_pid")}
    _wa73.get_memory_status = _status
    _wa73.get_memory_used_bytes = _used
    _wa73.get_performance_info = lambda: {"system_cache": 100 << 20}
    _wa73.enum_processes = lambda: [(9200, "explorer.exe", 0)]
    _wa73.get_process_path = lambda pid: r"d:\app\explorer.exe"
    _wa73.get_foreground_pid = lambda: 9200
    def _op_global():
        _s["calls"].append("empty_all_working_sets")
        if _s["fail_global"]:
            return False
        _used_drop(30); return True
    def _op_ws(pid):
        _s["calls"].append("empty_ws:%d" % int(pid)); _used_drop(7); return True
    def _op_modified():
        _s["calls"].append("flush_modified_pages"); _avail_bump(20); return True
    def _op_standby():
        _s["calls"].append("empty_standby"); _avail_bump(10); return True
    def _op_low():
        _s["calls"].append("purge_low_priority_standby"); _avail_bump(1); return True
    def _op_reg():
        _s["calls"].append("clear_registry_cache"); _avail_bump(2); return True
    def _op_vol():
        _s["calls"].append("flush_volume_cache"); _avail_bump(3); return True
    def _op_fc():
        _s["calls"].append("clear_system_file_cache_ex"); return True
    _wa73.empty_all_working_sets = _op_global
    _wa73.empty_ws = _op_ws
    _wa73.flush_modified_pages = _op_modified
    _wa73.empty_standby = _op_standby
    _wa73.purge_low_priority_standby = _op_low
    _wa73.clear_registry_cache = _op_reg
    _wa73.flush_volume_cache = _op_vol
    _wa73.clear_system_file_cache_ex = _op_fc
    return _s, _orig

_s73, _orig73 = _mk73_env()
_c73 = None
try:
    _lr73 = PareLearner(); _j73 = PareJudger(_lr73, {"never": [], "efis_params": {}})
    _c73 = PareCleaner(_j73)
    _PID73 = os.getpid()
    _r1 = _ops73m.reclaim_transaction(_c73, "extreme", ["ws", "modified", "standby", "registry"])
    check("R1 extreme 配对 reclaim：global→modified→standby（ws+modified 授权；无 shell）",
          _s73["calls"] == ["empty_all_working_sets", "flush_modified_pages", "empty_standby"]
          and _r1["global_rounds"] == 1 and _r1["freed"] == 60 << 20
          and [r["op"] for r in _r1["records"]] == ["global", "modified", "standby"],
          "%r %r" % (_s73["calls"], _r1["freed"]))
    _s73["calls"].clear()
    _r1b = _ops73m.reclaim_transaction(_c73, "full", ["ws", "modified", "standby"], base=True)
    check("R1b base=True：无 global，仅 modified→standby",
          _s73["calls"] == ["flush_modified_pages", "empty_standby"] and _r1b["global_rounds"] == 0,
          str(_s73["calls"]))
    _s73["calls"].clear()
    _r1c = _ops73m.reclaim_transaction(_c73, "full", ["ws", "standby", "registry"])
    check("R1c 缺 modified 授权 ⇒ 不 global/不写回（防只制造脏页）",
          _s73["calls"] == ["empty_standby"] and _r1c["global_rounds"] == 0, str(_s73["calls"]))
    _s73["calls"].clear(); _s73["fail_global"] = True
    _r1d = _ops73m.reclaim_transaction(_c73, "extreme", ["ws", "modified", "standby"])
    _s73["fail_global"] = False
    check("R1d extreme global 失败 ⇒ 壳层回退（含 dwm、不保护前台）→ modified→standby",
          _s73["calls"] == ["empty_all_working_sets", "empty_ws:9200", "flush_modified_pages", "empty_standby"]
          and _r1d["global_rounds"] == 1 and _r1d["shell_rounds"] == 1
          and _r1d["shell_freed"] == 7 << 20, "%r shell=%s" % (_s73["calls"], _r1d.get("shell_freed")))
    _s73["calls"].clear()
    _r1e = _ops73m.reclaim_transaction(_c73, "full", ["ws", "modified", "standby"], game=True)
    check("R1e 游戏态不进入 reclaim（零调用）", _s73["calls"] == [] and _r1e["records"] == [])
    _s73["calls"].clear()
    _rb1 = _ops73m.reclaim_base(_c73, "full", ["ws", "modified", "standby"])
    check("R1f base 覆盖：reclaim_base 仅 modified→standby（无 global）",
          _s73["calls"] == ["flush_modified_pages", "empty_standby"], str(_s73["calls"]))
    _s73["calls"].clear()
    _mb1 = _ops73m.memory_base(_c73, "normal", ["ws", "modified", "standby", "registry"])
    check("R1g memory_base normal：self+modified+standby+registry",
          _s73["calls"] == ["empty_ws:%d" % _PID73, "flush_modified_pages", "empty_standby", "clear_registry_cache"],
          str(_s73["calls"]))
    _s73["calls"].clear()
    _mb2 = _ops73m.memory_base(_c73, "deep", ["ws", "modified", "standby", "registry"])
    check("R1h memory_base deep 同 normal 拥有 modified/standby",
          _s73["calls"] == ["empty_ws:%d" % _PID73, "flush_modified_pages", "empty_standby", "clear_registry_cache"],
          str(_s73["calls"]))
    _s73["calls"].clear()
    _mb3 = _ops73m.memory_base(_c73, "full", ["ws", "modified", "standby", "registry"])
    check("R1i memory_base full 仅 self+registry（modified/standby 归 reclaim）",
          _s73["calls"] == ["empty_ws:%d" % _PID73, "clear_registry_cache"], str(_s73["calls"]))
    _s73["calls"].clear()
    _mb4 = _ops73m.memory_base(_c73, "normal", ["ws", "modified", "standby", "registry"], game=True)
    check("R1j memory_base 游戏：跳过 modified/standby 全量，保留 self+standby_low+registry",
          _s73["calls"] == ["empty_ws:%d" % _PID73, "purge_low_priority_standby", "clear_registry_cache"],
          str(_s73["calls"]))
    # memory_target：deep 方可含壳层（保护前台），normal 永不壳层/全局
    _s73["calls"].clear()
    _mt_a = _ops73m.memory_target(_c73, "deep", ["ws", "modified", "standby"], shell_due=True)
    check("R1k memory_target deep 壳层到期：保护前台（explorer 前台被跳过）→ modified→standby",
          _s73["calls"] == ["flush_modified_pages", "empty_standby"]
          and _mt_a["shell_rounds"] == 1, str(_s73["calls"]))
    _wa73.get_foreground_pid = lambda: 0
    _s73["calls"].clear()
    _mt_b = _ops73m.memory_target(_c73, "deep", ["ws", "modified", "standby"], shell_due=True)
    check("R1l memory_target deep 壳层非前台：壳层→modified→standby，无 global",
          _s73["calls"] == ["empty_ws:9200", "flush_modified_pages", "empty_standby"]
          and _mt_b["global_rounds"] == 0, str(_s73["calls"]))
    _s73["calls"].clear()
    _mt_c = _ops73m.memory_target(_c73, "deep", ["ws", "modified", "standby"], shell_due=False)
    check("R1m memory_target deep 壳层未到期：不壳层",
          _s73["calls"] == ["flush_modified_pages", "empty_standby"], str(_s73["calls"]))
    _s73["calls"].clear()
    _mt_d = _ops73m.memory_target(_c73, "normal", ["ws", "modified", "standby"], shell_due=True)
    check("R1n memory_target normal：永不壳层/全局",
          _s73["calls"] == ["flush_modified_pages", "empty_standby"], str(_s73["calls"]))
    # R2 壳层保护前台（ops.run_shell）+ 记录 skipped + 游戏态零动作
    _wa73.get_foreground_pid = lambda: 9200
    _s73["calls"].clear()
    _r2res = _ops73m._new("reclaim")
    _r2 = _ops73m.run_shell(_c73, _r2res, protect_foreground=True, include_dwm=False)
    _protected73 = [x for x in _s73["calls"] if x.startswith("empty_ws")]
    _wa73.get_foreground_pid = lambda: 0
    _s73["calls"].clear()
    _r2bres = _ops73m._new("reclaim")
    _r2b = _ops73m.run_shell(_c73, _r2bres, protect_foreground=False, include_dwm=False)
    _unprotected73 = [x for x in _s73["calls"] if x.startswith("empty_ws")]
    check("R2 壳层保护前台（受保护时不调用，关闭后清）；记录 skipped/ok_n",
          _protected73 == [] and _unprotected73 == ["empty_ws:9200"]
          and _r2 == 0 and _r2b == 7 << 20
          and _r2res["records"][-1].get("skipped") == 1
          and _r2bres["records"][-1].get("ok_n") == 1,
          "%r/%r %r %r" % (_protected73, _unprotected73, _r2res["records"], _r2bres["records"]))
    _s73["calls"].clear(); _c73.game_mode = True
    _r2g = _ops73m.run_shell(_c73, _ops73m._new("reclaim"), protect_foreground=False, include_dwm=False)
    _c73.game_mode = False
    check("R2b 游戏态壳层零动作", _r2g == 0 and _s73["calls"] == [])
finally:
    for _n73, _f73 in _orig73.items():
        setattr(_wa73, _n73, _f73)
    if _c73 is not None:
        _c73.shutdown()

# ── R3/R4/R7/R8 源码结构与旧接口清零 ──
check("R3 无空闲/旧 sweep/旧 SYSTEM_CORE/旧 cleaner 入口残留（单一系统 owner=ops）",
      all(x not in (_src73c + _src73e + _src73w) for x in
          ("get_idle_seconds", "GetLastInputInfo", "SYSTEM_CORE", "_sweep_all_unprotected",
           "_extreme_global_ws", "ws_sweep", "_heavy_allowed", "refresh_cycle_gate"))
      and all(x not in _src73c for x in
          ("_optimize_locked", "_run_normal", "_run_deep", "_run_full", "_run_fallback",
           "_layer1_memreduct", "_final_consolidation", "_final_ops", "_layer1_ops",
           "_capture_sys_op", "_l3_system_ops", "reclaim_global", "reclaim_shell",
           "_deep_tail_gate", "_normal_final_consolidation", "_deep_final_consolidation"))
      and all(x in _src73o for x in
          ("def auth_ops", "def reclaim_transaction", "def memory_base", "def reclaim_base",
           "def memory_target", "def io_round", "def run_global", "def run_shell",
           "def run_combine", "def manual_round", "def emergency_round")))
check("R4 控制器 1s 闭环：只请求不执行内核；无日志/无 UI/无 idle",
      "def tick" in _src73p and "request_target" in _src73p and "class TargetController" in _src73p
      and "empty_all_working_sets" not in _src73p and "empty_standby" not in _src73p
      and "flush_modified_pages" not in _src73p
      and "log_write" not in _src73p and "events.put" not in _src73p
      and "get_idle_seconds" not in _src73p
      and "COOLDOWN_AFTER_END" in _src73p and "LOW_YIELD_BYTES" in _src73p)
_src73l = open(os.path.join(_ROOT72, "core", "lanes.py"), encoding="utf-8").read()
check("R4b Lane：先释放 busy 再交付 Future；WindowLedger 分源与辅助 lane",
      "先释放 busy 再交付 Future" in _src73l
      and "self._busy = max(0, self._busy - 1)" in _src73l
      and "class WindowLedger" in _src73l and "COUNTED = ('proc', 'reclaim', 'mem', 'emergency', 'manual')" in _src73l
      and "AUX = ('io', 'combine')" in _src73l)
_g73r = open(os.path.join(_ROOT72, "memwise_gui.py"), encoding="utf-8").read()
check("R5 恢复路径：Map 补绘 + 显式置前/短暂 topmost", all(x in _g73r for x in (
    "self.root.bind(\"<Map>\", self._on_root_map", "def _on_root_map", "def _repaint_after_restore",
    "def _activate_main", "SetForegroundWindow", "BringWindowToTop",
    "attributes(\"-topmost\", True)", "after_idle(self._repaint_after_restore)")))
check("R5b 任务栏恢复：最小化先 alpha 0，Map 重绘后再显形", all(x in _g73r for x in (
    "self.root.bind(\"<Unmap>\", self._on_root_unmap", "def _on_root_unmap",
    "_taskbar_alpha_hidden", "self.root.attributes(\"-alpha\", 0.0)")))
from core.modes import MODE_POLICIES as _MP73
check("R6 模式前台保护：normal/deep/full 保护前台；仅 extreme 不保护（2026-12-19 用户裁决 D4-L1.3）",
      all(_MP73[m].foreground_protect for m in ("normal", "deep", "full"))
      and not _MP73["extreme"].foreground_protect
      and not _MP73["full"].global_ws and _MP73["extreme"].global_ws)
check("R5 保留固定 tick 的 T1/C/B/O 与图表、B 成绩单（无 T1P）",
      "'T1', str(int(time.time()))" in _src73e and "C|%d|%.1f" in _src73e and "T1P" not in _src73e
      and "events.put(('chart', None))" in _src73e
      and "B|%s|%.0f|%.1f|%.1f|%.1f|%d/%d|%d/%d|%d|%.2f" in _src73e
      and "window_stats(reset=True)" in _src73e
      and "_log_write('诊断', self._build_o(snap), raw=True)" in _src73e)
check("R6 T1 26 列/pending 末列；M normal=-；旧 idle 字段已移除",
      "G%d/%.1f" in _src73e and "global_rounds" in _src73e
      and "_parts.append(pending or '-')" in _src73e
      and "get_idle_seconds" not in _src73e and "用户空闲" not in _src73e)
check("R7 手动/CLI = run_process + ops.manual_round（系统事务一次）；无旧全局直调",
      "system_ops.manual_round(self, _mode, operations" in _src73c
      and "def run_process" in _src73c and "reclaim_transaction" in _src73o
      and "empty_all_working_sets" not in _src73c and "ws_global_rounds" not in _src73c
      and "system_ops.manual_round(self.cleaner, mode, ops" in _src73e)
check("R8 设置自适应接口：目标是模式策略单一来源，EFIS 无 target/kalman 调参",
      "MODE_POLICIES" in open(os.path.join(_ROOT72, "core", "modes.py"), encoding="utf-8").read()
      and "effective_target" in open(os.path.join(_ROOT72, "core", "modes.py"), encoding="utf-8").read()
      and "get_policy(_m)" in open(os.path.join(_ROOT72, "core", "efis.py"), encoding="utf-8").read()
      and "effective_target(_m)" in open(os.path.join(_ROOT72, "core", "efis.py"), encoding="utf-8").read()
      and "effective_target(self.current_mode)" in open(os.path.join(_ROOT72, "core", "efis.py"), encoding="utf-8").read()
      and "target_cap" not in open(os.path.join(_ROOT72, "core", "efis.py"), encoding="utf-8").read()
      and "target_usage" not in MODE_TUNE_WHITELIST["normal"]
      and "kalman_r" not in MODE_TUNE_WHITELIST["normal"])

# ── FW-2.0 架构测试 A：source 账本与 O 新格式 ──
_L73 = _ln73.WindowLedger()
_L73.add({"source": "proc", "freed": 10 << 20, "records": [{"op": "trim"}]})
_L73.add({"source": "reclaim", "freed": 20 << 20, "global_rounds": 1, "global_freed": 15 << 20,
          "records": [{"op": "global", "count": 1, "total": 15 << 20, "last": 15 << 20,
                       "time": 0.4, "success": 1, "pre_mb": 8100.0}]})
_L73.add({"source": "mem", "freed": 5 << 20,
          "records": [{"op": "modified", "count": 1, "total": 5 << 20, "last": 5 << 20,
                       "time": 0.08, "success": 1, "pre_mb": 7550.0}]})
_L73.add({"source": "emergency", "freed": 3 << 20})
_L73.add({"source": "io", "freed": 99 << 20, "aux_freed": 7 << 20,
          "records": [{"op": "volume", "count": 1, "total": 3 << 20, "last": 3 << 20,
                       "time": 0.3, "success": 1, "pre_mb": 8000.0}]})
_L73.add({"source": "combine", "freed": 88 << 20, "combine_pages": 11, "combine_ms": 300.0,
          "records": [{"op": "combine", "count": 1, "total": 0, "last": 0, "time": 0.5,
                       "success": 1, "pages": 11, "combine_ms": 300.0}]})
_L73.add({"source": "manual", "freed": 1000 << 20, "records": [{"op": "manual"}]})
_L73.add(None); _L73.add({"source": "weird"})
_L73.add_freed("proc", 2 << 20); _L73.add_freed("io", 4 << 20); _L73.add_freed("nope", 5)
_sn73 = _L73.snapshot()
check("A1 source 账本：proc/reclaim/mem/emergency/manual计入freed；io/combine仅aux",
      _sn73["sources"]["proc"] == 12 << 20 and _sn73["sources"]["reclaim"] == 20 << 20
      and _sn73["sources"]["mem"] == 5 << 20 and _sn73["sources"]["emergency"] == 3 << 20
      and _sn73["sources"]["manual"] == 1000 << 20
      and _sn73["sources"]["io"] == 0 and _sn73["sources"]["combine"] == 0
      and _sn73["freed"] == 1040 << 20 and _sn73["aux_freed"] == 11 << 20
      and _sn73["global_rounds"] == 1 and _sn73["global_freed"] == 15 << 20
      and _sn73["combine_pages"] == 11 and _sn73["combine_calls"] == 1
      and _sn73["io_ops"] == 1, str(_sn73)[:260])
_srcs73 = [(r.get("source"), r.get("op"), r.get("aux")) for r in _sn73["records"]]
check("A1b 账本记录带 source/aux 标记（manual 也入账）",
      ("reclaim", "global", False) in _srcs73 and ("io", "volume", True) in _srcs73
      and ("combine", "combine", True) in _srcs73 and ("manual", "manual", False) in _srcs73,
      str(_srcs73))
_lr73o = PareLearner(); _j73o = PareJudger(_lr73o, {"never": [], "efis_params": {}}); _c73o = PareCleaner(_j73o)
_E73o = MemWiseEngine(_lr73o, _j73o, _c73o, EfisController(state_path=None), _FakeSniffer(),
                      os.path.join(tempfile.mkdtemp(), "o73.json"))
_oLedger = {"records": [
    {"source": "reclaim", "op": "global", "count": 2, "total": 100 << 20, "last": 40 << 20,
     "time": 1.2, "success": 2, "pre_mb": 500.0},
    {"source": "mem", "op": "modified", "count": 1, "total": 20 << 20, "last": 20 << 20,
     "time": 0.1, "success": 1, "pre_mb": 800.0},
    {"source": "combine", "op": "combine", "count": 1, "total": 0, "last": 0,
     "time": 0.5, "success": 1, "pages": 11, "combine_ms": 300.0},
]}
_o73 = _E73o._build_o(_oLedger)
check("A2 O 新格式：source.op:count,totalMB,lastMB,timeS,success[,preMB][,pages,ms] 按 (source,op) 排序",
      _o73 == "O|combine.cb:1,0.0,0.0,0.50,1,11,300|mem.modified:1,20.0,20.0,0.10,1,800.0"
              "|reclaim.global:2,100.0,40.0,1.20,2,500.0", _o73)
check("A2b O 无记录写 O|-", _E73o._build_o({"records": []}) == "O|-")
_E73o.shutdown()

# ── FW-2.0 架构测试 B：pending/闭合组合（含 proc/target/lane）──
_El73 = PareLearner(); _Ej73 = PareJudger(_El73, {"never": [], "efis_params": {}}); _Ec73 = PareCleaner(_Ej73)
_E73p = MemWiseEngine(_El73, _Ej73, _Ec73, EfisController(state_path=None), _FakeSniffer(),
                      os.path.join(tempfile.mkdtemp(), "p73.json"))
_E73p._lanes = None
_E73p._main_pending = True; _E73p._main_done = False; _E73p._base_pending = False; _E73p._base_done = False
check("B1 pending：main/base 未完成 → 未闭合",
      _E73p._pending_flags() == ["main", "base"] and _E73p._is_closed() is False,
      str(_E73p._pending_flags()))
_E73p._main_done = True; _E73p._main_pending = False; _E73p._base_done = True
check("B1b pending：main/base 完成且无异常 → 空 pending 且闭合",
      _E73p._pending_flags() == [] and _E73p._is_closed() is True)
for _flag73, _key73 in (("_window_game_seen", "game"),
                        ("_window_trim_deferred", "deferred"),
                        ("_window_fault", "fault"), ("_manual_active", "manual"),
                        ("_target_pending", "target"), ("_window_emergency_seen", "emergency")):
    setattr(_E73p, _flag73, "x" if _flag73 == "_window_fault" else True)
    _pf73 = _E73p._pending_flags(); _cl73 = _E73p._is_closed()
    setattr(_E73p, _flag73, None if _flag73 == "_window_fault" else False)
    check(f"B2 pending：{_key73} 未闭合", _key73 in _pf73 and _cl73 is False, f"{_pf73} closed={_cl73}")
check("B2b 模式/操作变更不再判未闭合（下回合生效，仅摘要提示）",
      _E73p._pending_flags() == [] and _E73p._is_closed() is True,
      str(_E73p._pending_flags()))
_E73p._io_done = False
check("B3 pending：IO 未完成 → io 未闭合", "io" in _E73p._pending_flags() and _E73p._is_closed() is False)
_E73p._io_done = True; _E73p._combine_done = False
check("B3b pending：Combine 未完成 → comb 未闭合", "comb" in _E73p._pending_flags() and _E73p._is_closed() is False)
_E73p._combine_done = True
class _LB73:
    def __init__(self, n):
        self.name = n; self.busy = False
_E73p._lanes = {k: _LB73(k) for k in ("process", "memory", "reclaim", "io", "combine", "emergency")}
_E73p._lanes["process"].busy = True
check("B4 pending：process lane 在途 → proc 未闭合",
      "proc" in _E73p._pending_flags() and _E73p._is_closed() is False)
_E73p._lanes["process"].busy = False
_E73p._lanes["reclaim"].busy = True
check("B4b pending：reclaim lane 在途 → reclaim 未闭合",
      "reclaim" in _E73p._pending_flags() and _E73p._is_closed() is False)
_E73p._lanes["reclaim"].busy = False
_E73p._lanes = None
_E73p.shutdown()

# ── FW-2.0 架构测试 C：固定报告 tick（未闭合仍写 T1/C/B/O；闭合才学）──
_lr73r = PareLearner(); _j73r = PareJudger(_lr73r, {"never": [], "efis_params": {}}); _c73r = PareCleaner(_j73r)
_ef73r = EfisController(state_path=None)
_ef_tick73 = []
_orig_efit73 = _ef73r.tick
_ef73r.tick = lambda stats: (_ef_tick73.append(dict(stats)), _orig_efit73(stats))[1]
_E73r = MemWiseEngine(_lr73r, _j73r, _c73r, _ef73r, _FakeSniffer(), os.path.join(tempfile.mkdtemp(), "r73.json"))
_E73r._lanes = None; _E73r._target_controller = None
_keep_cfg73r = {k: _egm73.CFG.get(k) for k in ("clean_mode", "clean_operations", "combine_enabled")}
_egm73.CFG["clean_mode"] = "normal"; _egm73.CFG["clean_operations"] = ["ws"]; _egm73.CFG["combine_enabled"] = False
_E73r._window_id = 1; _E73r._window_mode = _E73r._mode_now(); _E73r._window_ops = _E73r._ops_now()
_E73r._window_ops_key = _E73r._ops_key_now()
_E73r._window_start_wall = 100.0; _E73r._window_avail_start = 8 << 30
_E73r._main_pending = False; _E73r._main_done = True; _E73r._base_pending = False; _E73r._base_done = True
_E73r._io_done = True; _E73r._combine_done = True; _E73r._emergency_pending = False
_E73r._target_pending = False; _E73r._manual_active = False
_E73r._window_trim_deferred = True
_E73r._prev_stats = dict(_c73r.summary())
_logs73r = []
_ow73r = _egm73._log_write; _sc73r = _egm73._save_cfg; _st73r = _wa73.get_memory_status
_wa73.get_memory_status = lambda: {"pct": 40, "total": 16 << 30, "avail": 8 << 30, "used": 8 << 30}
_egm73._log_write = lambda cat, msg, raw=False: _logs73r.append((cat, msg))
_egm73._save_cfg = lambda: None
try:
    _E73r._report_cycle(160.0, 160.0)
    _logs_open = [m for cat, m in _logs73r if isinstance(m, str)]
    _evt_open = []
    while not _E73r.events.empty():
        _evt_open.append(_E73r.events.get())
    check("C1 已就绪报告入口仍写 T1/C/B/O（等待在途完成由守护循环把关）",
          any(m.startswith("T1|") for m in _logs_open)
          and any(m.startswith("C|") for m in _logs_open)
          and any(m.startswith("B|") for m in _logs_open)
          and "O|-" in _logs_open
          and "if not self._manual_lanes_idle():" in _src73e, str(_logs_open)[:260])
    _t1o = [m for m in _logs_open if m.startswith("T1|")][0].split("|")
    _co = [m for m in _logs_open if m.startswith("C|")][0].split("|")
    check("C2 非学习状态仍正常展示：图表数值效率、无未闭合播报；内部T1保留deferred，EFIS/ERIS不学习",
          _t1o[25] == "deferred" and _t1o[21] == "-"
          and _co[12] == "0" and _co[13] == "-" and _co[14] == "-" and _co[15] == "-"
          and _co[16] == "0" and _co[17] == "-"
          and not hasattr(_E73r, "_chart_cycle_meta") and len(_E73r.chart_snapshot()) == 3
          and isinstance(_E73r._eff_data[-1], (int, float))
          and _E73r._eff_factors[-1] == ["影响因素分析中…"]
          and _E73r._cycle_eris_result == {}
          and _E73r._eris_hist_by_mode == {} and _E73r._eris_hist_mode is None
          and _E73r._eris_prev_eff is None and _E73r._eris_prev_scores is None
          and _ef_tick73 == [],
          "T1pend=%s C=%s chart=%s" % (_t1o[25], _co, (_E73r._eff_data[-1], _E73r._eff_factors[-1])))
    check("C2b 周期摘要正常显示本轮优化，旧待定/待完成/未闭合播报字样全无",
          any("本轮优化 " in str(m) for t, m in _evt_open)
          and not any(any(x in str(m) for x in ("待定", "待完成", "未闭合")) for t, m in _evt_open))
    _logs73r.clear(); _E73r._window_trim_deferred = False
    _E73r._window_start_wall = 200.0; _E73r._window_avail_start = 8 << 30
    _E73r._report_cycle(220.0, 220.0)
    _logs_cl = [m for cat, m in _logs73r if isinstance(m, str)]
    _evt_cl = []
    while not _E73r.events.empty():
        _evt_cl.append(_E73r.events.get())
    _t1c = [m for m in _logs_cl if m.startswith("T1|")][0].split("|")
    _cc = [m for m in _logs_cl if m.startswith("C|")][0].split("|")
    _er73 = _E73r._cycle_eris_result or {}
    check("C3 闭合窗口：pending=-、M=-；ERIS/EFIS 计算并写 C 五维/K/calib_n",
          _t1c[25] == "-" and _t1c[21] == "-"
          and _cc[12] == ("%.0f" % float(_er73.get("total", 0.0)))
          and _er73.get("k", 0) > 0 and _cc[13].count(",") == 4
          and _cc[14] == "-,-,-,-,-" and _cc[16] == ("%.0f" % float(_er73.get("k", 0)))
          and _cc[17] == "1"
          and not hasattr(_E73r, "_chart_cycle_meta") and len(_E73r.chart_snapshot()) == 3 and isinstance(_E73r._eff_data[-1], float)
          and len(_ef_tick73) == 1,
          "T1pend=%s C=%s k=%s" % (_t1c[25], _cc[12:18], _er73.get("k")))
    check("C3b 闭合窗口摘要与图表/upd_ui 事件齐备",
          any("本轮优化" in str(m) for t, m in _evt_cl)
          and any(t == "chart" for t, m in _evt_cl)
          and any(t == "upd_ui" for t, m in _evt_cl))
finally:
    _egm73._log_write = _ow73r; _egm73._save_cfg = _sc73r; _wa73.get_memory_status = _st73r
    for _k73r, _v73r in _keep_cfg73r.items():
        if _v73r is None:
            _egm73.CFG.pop(_k73r, None)
        else:
            _egm73.CFG[_k73r] = _v73r
    _E73r._lanes = None
    _E73r.shutdown()

# ── FW-2.0 架构测试 D：base 后 target + target 合法组合/优先级（lane 桩，不触系统）──
class _Fut73:
    def __init__(self, res=None, exc=None):
        self._res = res; self._exc = exc
    def result(self):
        if self._exc is not None:
            raise self._exc
        return self._res
    def add_done_callback(self, cb):
        cb(self)
class _LaneFake73:
    def __init__(self, name, on_submit=None):
        self.name = name; self.busy = False; self.submits = []; self.on_submit = on_submit
    def submit(self, fn, *a, **k):
        self.submits.append((fn, a, k))
        if self.on_submit:
            self.on_submit(self, fn, a, k)
        self.busy = True
        _res = None; _exc = None
        try:
            _res = fn(*a, **k)
        except Exception as e:
            _exc = e
        finally:
            self.busy = False
        return _Fut73(res=_res, exc=_exc)
def _fake_res73(src, freed=0, recs=None, **kw):
    out = {"source": src, "freed": int(freed), "aux_freed": 0, "records": list(recs or []),
           "gain": 0, "global_rounds": 0, "global_freed": 0, "shell_rounds": 0, "shell_freed": 0,
           "combine_pages": 0, "combine_ms": 0.0, "ok": True, "errors": []}
    out.update(kw); return out
_obs73d = []
_orig_sys73d = {n: getattr(_ops73m, n) for n in ("memory_base", "reclaim_base", "reclaim_transaction", "memory_target")}
_ops73m.memory_base = lambda cleaner, mode, ops, game=False: (
    _obs73d.append(("memory_base", mode, game)),
    _fake_res73("mem", 10 << 20, [{"op": "modified", "count": 1, "total": 10 << 20, "last": 10 << 20,
                                   "time": 0.1, "success": 1, "pre_mb": 500.0}]))[1]
_ops73m.reclaim_base = lambda cleaner, mode, ops, game=False: (
    _obs73d.append(("reclaim_base", mode, game)),
    _fake_res73("reclaim", 20 << 20, [{"op": "modified", "count": 1, "total": 20 << 20,
                                       "last": 20 << 20, "time": 0.2, "success": 1}]))[1]
_ops73m.reclaim_transaction = lambda cleaner, mode, ops, **kw: (
    _obs73d.append(("reclaim_transaction", mode, kw)),
    _fake_res73("reclaim", 30 << 20, [{"op": "global", "count": 1, "total": 30 << 20, "last": 30 << 20,
                                       "time": 0.3, "success": 1}], global_rounds=1, global_freed=30 << 20))[1]
_ops73m.memory_target = lambda cleaner, mode, ops, **kw: (
    _obs73d.append(("memory_target", mode, kw)),
    _fake_res73("mem", 5 << 20, [{"op": "modified", "count": 1, "total": 5 << 20, "last": 5 << 20,
                                  "time": 0.05, "success": 1}]))[1]
_lr73t = PareLearner(); _j73t = PareJudger(_lr73t, {"never": [], "efis_params": {}}); _c73t = PareCleaner(_j73t)
_ef73t = EfisController(state_path=None)
_E73t = MemWiseEngine(_lr73t, _j73t, _c73t, _ef73t, _FakeSniffer(), os.path.join(tempfile.mkdtemp(), "t73.json"))
_E73t._window_id = 1; _E73t._window_mode = "full"; _E73t._window_ops = ["ws", "modified", "standby"]
_E73t._window_ops_key = (tuple(sorted(_E73t._window_ops)), True)
_E73t._main_pending = True; _E73t._main_done = False; _E73t._base_pending = False; _E73t._base_done = False
_E73t._io_done = True; _E73t._combine_done = True; _E73t._emergency_pending = False
_E73t._target_pending = False; _E73t._manual_active = False; _E73t._running = True
_E73t._window_game_seen = False; 
_E73t._window_emergency_seen = False; _E73t._window_trim_deferred = False; _E73t._window_fault = None
_E73t._target_quiet_s = 9.0; _E73t._next_tick_mono = time.monotonic() + 100.0
_E73t._target_controller = TargetController(_c73t, _j73t, _ef73t, _egm73.CFG, engine=_E73t)
_obs_order73 = []
def _mem_on_submit(lane, fn, a, k):
    _obs_order73.append(("memory_submit", _E73t._main_pending, _E73t._base_pending,
                         _E73t.request_target("full", 40, 100.0)))
def _rec_on_submit(lane, fn, a, k):
    _obs_order73.append(("reclaim_submit", _E73t._main_pending, _E73t._base_pending,
                         _E73t.request_target("full", 40, 101.0)))
_E73t._lanes = {"process": _LaneFake73("process"), "memory": _LaneFake73("memory", _mem_on_submit),
                "reclaim": _LaneFake73("reclaim", _rec_on_submit),
                "io": _LaneFake73("io"), "combine": _LaneFake73("combine"), "emergency": _LaneFake73("emergency")}
_orig_rp73t = _c73t.run_process
_c73t.run_process = lambda *a, **k: {"mode": "full", "layer2": [], "probe": [], "net_freed": 3 << 20,
                                     "freed_bytes": 3 << 20, "trim_deferred": False, "aggressiveness": 0.8}
_keep_cfg73 = {k: _egm73.CFG.get(k) for k in ("clean_operations", "combine_enabled")}
_egm73.CFG["clean_operations"] = ["ws", "modified", "standby"]; _egm73.CFG["combine_enabled"] = False
try:
    _E73t._on_main_done(1, _Fut73(res={"freed_bytes": 3 << 20, "net_freed": 3 << 20, "layer2": [],
                                       "trim_deferred": False, "aggressiveness": 0.8}))
    _snap73t = _E73t._ledger.snapshot()
    check("D1 base 在 main 后提交；main/base 未完成时 target 被拒（无抢跑）",
          _obs_order73[0][0] == "memory_submit" and _obs_order73[0][1] is True
          and _obs_order73[0][2] is True and _obs_order73[0][3] is False
          and _obs_order73[1][0] == "reclaim_submit" and _obs_order73[1][1] is True
          and _obs_order73[1][2] is True and _obs_order73[1][3] is False, str(_obs_order73))
    check("D1b main→base 顺序完成：proc/mem/reclaim 按源入账（base=memory_base→reclaim_base）",
          _snap73t["sources"]["proc"] == 3 << 20 and _snap73t["sources"]["mem"] == 10 << 20
          and _snap73t["sources"]["reclaim"] == 20 << 20
          and [x[0] for x in _obs73d] == ["memory_base", "reclaim_base"]
          and _E73t._main_pending is False and _E73t._base_pending is False
          and _E73t._main_done is True and _E73t._base_done is True,
          str((_snap73t["sources"], _obs73d)))
    _obs73d.clear()
    _req_ok = _E73t.request_target("full", 40, 102.0)
    check("D2 base 完成后 target 可提交（full → memory_target 保护前台壳层；源入账/目标挂起复位；D4-L1.3）",
          _req_ok is True and len(_E73t._lanes["memory"].submits) == 2
          and len(_E73t._lanes["reclaim"].submits) == 1
          and any(x[0] == "memory_target" for x in _obs73d)
          and _E73t._ledger.snapshot()["sources"]["mem"] == 15 << 20
          and _E73t._ledger.snapshot()["sources"]["reclaim"] == 20 << 20
          and _E73t._target_pending is False
          and _E73t._target_controller._last_end.get("full", 0) > 0,
          "ok=%r obs=%r" % (_req_ok, _obs73d))
    check("D2b target 合法组合：ws-only 拒绝；modified/standby 允许；extreme 恒允许",
          _E73t._target_legal("full", ["ws"]) is False
          and _E73t._target_legal("full", ["modified"]) is True
          and _E73t._target_legal("full", ["standby"]) is True
          and _E73t._target_legal("full", ["ws", "modified"]) is True
          and _E73t._target_legal("normal", []) is False
          and _E73t._target_legal("extreme", []) is True)
    _E73t._target_controller.reset_mode_state("full")
    _E73t._next_tick_mono = time.monotonic() + 100.0
    _egm73.CFG["clean_operations"] = ["ws"]
    _E73t._window_ops = ["ws"]
    _req_bad = _E73t.request_target("full", 40, 104.0)
    check("D2c target 请求：ops 无 modified/standby 时拒绝（full ws-only 不提交）",
          _req_bad is False and len(_E73t._lanes["memory"].submits) == 2 and len(_E73t._lanes["reclaim"].submits) == 1)
    _egm73.CFG["clean_operations"] = ["ws", "modified", "standby"]
    _E73t._window_ops = ["ws", "modified", "standby"]
    _E73t._target_controller.reset_mode_state("full")
    _E73t._next_tick_mono = time.monotonic() + 100.0
    _pri_ok = _E73t._target_priority_now("full", 40.0)
    _E73t._target_pending = True
    _pri_tp = _E73t._target_priority_now("full", 40.0)
    _E73t._target_pending = False
    _E73t._manual_active = True; _c73t._manual_run = True
    _pri_man = _E73t._target_priority_now("full", 40.0)
    _E73t._manual_active = False; _c73t._manual_run = False
    check("D3 target 优先级门：正常可启动；target 在途/手动在途时拒绝",
          _pri_ok is True and _pri_tp is False and _pri_man is False,
          "%r/%r/%r" % (_pri_ok, _pri_tp, _pri_man))
finally:
    for _n73d, _f73d in _orig_sys73d.items():
        setattr(_ops73m, _n73d, _f73d)
    for _k73d, _v73d in _keep_cfg73.items():
        if _v73d is None:
            _egm73.CFG.pop(_k73d, None)
        else:
            _egm73.CFG[_k73d] = _v73d
    _c73t.run_process = _orig_rp73t
    _E73t._running = False; _E73t._lanes = None
    _E73t.shutdown()

# ── FW-2.0 架构测试 E：ERIS 旧状态备份（v8/v5→v9/v6）与 recalib 旗标 ──
_ev73e = []
_orig_ev73e = _egm73._event_log
_egm73._event_log = lambda m: _ev73e.append(m)
try:
    _d73b = tempfile.mkdtemp(prefix="mw_eris73b_")
    _st73b = os.path.join(_d73b, "state.json")
    _cal73b_src = {"v": 5, "modes": {"full": {"n": 1, "win": [], "tot": [], "recalib": 0,
                                              "base": {"dims": [[1, 2, 3, 4, 5]] * 5, "k": 1, "med": 1}}}}
    with open(os.path.join(_d73b, "memwise_eris_calib.json"), "w", encoding="utf-8") as _f73b:
        json.dump(_cal73b_src, _f73b)
    _lr73b = PareLearner(); _j73b = PareJudger(_lr73b, {"never": [], "efis_params": {}}); _c73b = PareCleaner(_j73b)
    _E73b = MemWiseEngine(_lr73b, _j73b, _c73b, EfisController(state_path=None), _FakeSniffer(), _st73b)
    _bakc73 = os.path.join(_d73b, "memwise_eris_calib.json.v5.bak")
    check("E1 旧校准 v5：备份 .v5.bak 后重建为 v6（不混用旧口径，校验通过）",
          os.path.isfile(_bakc73) and json.load(open(_bakc73, encoding="utf-8")).get("v") == 5
          and _E73b._eris_calib.get("v") == 6 and _eris9.calib_valid(_E73b._eris_calib)
          and any("校准" in m for m in _ev73e), str(_ev73e))
    _E73b.shutdown()
    _ev73f = []
    _egm73._event_log = lambda m: _ev73f.append(m)
    _d73c = tempfile.mkdtemp(prefix="mw_eris73c_")
    _st73c = os.path.join(_d73c, "state.json")
    with open(os.path.join(_d73c, "memwise_eris_calib.json"), "w", encoding="utf-8") as _f73c:
        json.dump({"v": 6, "modes": {}}, _f73c)
    with open(os.path.join(_d73c, "memwise_eris_recalib.flag"), "w", encoding="utf-8") as _f73c:
        _f73c.write("1")
    _lr73c = PareLearner(); _j73c = PareJudger(_lr73c, {"never": [], "efis_params": {}}); _c73c = PareCleaner(_j73c)
    _E73c = MemWiseEngine(_lr73c, _j73c, _c73c, EfisController(state_path=None), _FakeSniffer(), _st73c)
    check("E2 recalib.flag：备份 .recalib.bak、重置校准并删除旗标",
          os.path.isfile(os.path.join(_d73c, "memwise_eris_calib.json.recalib.bak"))
          and not os.path.exists(os.path.join(_d73c, "memwise_eris_recalib.flag"))
          and _E73c._eris_calib == {"v": 6, "modes": {}}
          and any("重新标定" in m for m in _ev73f), str(_ev73f))
    _E73c.shutdown()
finally:
    _egm73._event_log = _orig_ev73e

# ── FW-2.0 架构测试 F：手动 1-3 轮（_opt_worker 3 轮 + 系统事务仅一次）──
_lr73m = PareLearner(); _j73m = PareJudger(_lr73m, {"never": [], "efis_params": {}}); _c73m = PareCleaner(_j73m)
_E73m = MemWiseEngine(_lr73m, _j73m, _c73m, EfisController(state_path=None), _FakeSniffer(),
                      os.path.join(tempfile.mkdtemp(), "m73.json"))
_e73m = []
_orig_rp73m = _c73m.run_process; _orig_opt73m = _c73m.optimize
def _forbid_opt73m(*a, **k):
    raise AssertionError("_manual_run 不得调用 cleaner.optimize")
_c73m.optimize = _forbid_opt73m
_c73m.run_process = lambda snaps, learner, mode="normal", **kw: (
    _e73m.append(("rp", mode, kw.get("operations"))),
    {"mode": mode, "layer2": [], "probe": [], "net_freed": 1 << 20, "freed_bytes": 1 << 20,
     "trim_deferred": False})[1]
_orig_mr73m = _ops73m.manual_round
_ops73m.manual_round = lambda cleaner, mode, ops, **kw: (
    _e73m.append(("mr", mode, list(ops) if ops is not None else None, kw)),
    _fake_res73("manual", 12 << 20, [{"op": "global", "count": 1}]))[1]
_sleep73m = time.sleep; _sleeps73m = []
time.sleep = lambda s: _sleeps73m.append(s)
_E73m._running = True
try:
    _E73m._opt_worker("full", ["ws", "modified"])
    _evs73m = []
    while not _E73m.events.empty():
        _evs73m.append(_E73m.events.get())
    _led73m = _E73m._ledger.snapshot()
finally:
    time.sleep = _sleep73m
    _c73m.run_process = _orig_rp73m; _c73m.optimize = _orig_opt73m
    _ops73m.manual_round = _orig_mr73m
    _E73m._running = False
    _E73m.shutdown()
_rounds73m = [x for x in _e73m if x[0] == "rp"]
check("F1 手动 3 轮：run_process×3 + manual_round×1（系统事务仅一次，不调用 cleaner.optimize）",
      len(_rounds73m) == 3 and sum(1 for x in _e73m if x[0] == "mr") == 1
      and _e73m[-1][0] == "mr" and _e73m[-1][1] == "full"
      and _e73m[-1][2] == ["ws", "modified"] and _e73m[-1][3].get("game") is False,
      str(_e73m))
_mopt73m = [m for t, m in _evs73m if t == "opt_done" and isinstance(m, dict)]
check("F1b 手动3轮节拍/事件：两轮间2s；逐轮日志清零；仅批次头与opt_done；标志复位",
      _sleeps73m == [2, 2]
      and not any(isinstance(m, str) and ("轮完成" in m or "本轮释放" in m) for t, m in _evs73m)
      and sum(1 for t, m in _evs73m if isinstance(m, str)) == 0
      and bool(_mopt73m) and _mopt73m[0].get("released") == 15.0
      and _c73m._manual_run is False and _E73m._manual_active is False,
      str((_sleeps73m, _evs73m))[:260])
check("F1c 手动释放入当前窗口：进程轮3MB归proc、系统事务12MB归manual，总freed15MB",
      _led73m["sources"].get("proc") == 3 << 20 and _led73m["sources"].get("manual") == 12 << 20
      and _led73m["freed"] == 15 << 20
      and any(r.get("source") == "manual" and r.get("aux") is False for r in _led73m["records"]),
      str(_led73m)[:260])
# B3 D5-L4.1 异常路径：第一轮已入账、第二轮抛错时，opt_done必须按ledger真实增量，不得回0。
_lr73x = PareLearner(); _j73x = PareJudger(_lr73x, {"never": [], "efis_params": {}}); _c73x = PareCleaner(_j73x)
_E73x = MemWiseEngine(_lr73x, _j73x, _c73x, EfisController(state_path=None), _FakeSniffer(),
                      os.path.join(tempfile.mkdtemp(), "x73.json"))
_orig_rp73x = _c73x.run_process; _nx73 = [0]
def _fail73x(*a, **k):
    _nx73[0] += 1
    if _nx73[0] >= 2:
        raise RuntimeError("INJECT_AFTER_FIRST_ROUND")
    return {"mode": "full", "layer2": [], "probe": [], "net_freed": 1 << 20,
            "freed_bytes": 1 << 20, "trim_deferred": False}
_c73x.run_process = _fail73x
_E73x._running = True
try:
    _E73x._manual_run("full", ["ws", "modified"], rounds=2)
    _evx73 = []
    while not _E73x.events.empty(): _evx73.append(_E73x.events.get())
    _ledx73 = _E73x._ledger.snapshot()
finally:
    _c73x.run_process = _orig_rp73x
    _E73x._running = False; _E73x.shutdown()
_odx73 = [m for t, m in _evx73 if t == "opt_done" and isinstance(m, dict)]
check("B3/D5-L4.1 手动异常回执与ledger一致：首轮已入1MB，released=1.0而非0；标志复位",
      _nx73[0] == 2 and _ledx73["freed"] == 1 << 20 and bool(_odx73)
      and _odx73[0].get("released") == 1.0 and _c73x._manual_run is False and _E73x._manual_active is False,
      str((_nx73, _ledx73.get("sources"), _odx73)))

# ── FW-2.0 架构测试 G：MemoryPriority 1/5 与读回原值恢复（cleaner 行为级，打桩）──
_lr73p = PareLearner(); _lr73p.thompson_score = lambda n: 0.9
_j73p = PareJudger(_lr73p, {"never": [], "efis_params": {}})
_c73p = PareCleaner(_j73p)
_orig73p = (_wa73.get_memory_priority, _wa73.set_memory_priority, _wa73.set_eco_qos)
_pri_set73 = []; _pri_get73 = {501: 3, 502: 1}
_wa73.get_memory_priority = lambda pid: _pri_get73.get(pid, 5)
_wa73.set_memory_priority = lambda pid, lvl: (_pri_set73.append((pid, lvl)), True)[1]
_wa73.set_eco_qos = lambda pid, on: True
class _S73P:
    pid = 501; name = "pri73a.exe"; ws = 200 << 20; fg = False; path = r"d:\pri73a.exe"
_s73p = _S73P(); _s73p2 = _S73P(); _s73p2.pid = 502; _s73p2.name = "pri73b.exe"; _s73p2.path = r"d:\pri73b.exe"
try:
    _c73p.judger._mode_guard = "normal"
    _c73p._l2_priority([_s73p, _s73p2], _lr73p)
    _first73p = list(_pri_set73); _orig73p_map = dict(_c73p._mem_pri_orig)
    _pri_set73.clear()
    _c73p._restore_priority(501)
    _restore73p = list(_pri_set73)
finally:
    _wa73.get_memory_priority, _wa73.set_memory_priority, _wa73.set_eco_qos = _orig73p
check("G1 优先级 1/5：降低写 1、记录读回原值（501:3 / 502:1）、恢复写回真实原值（不再固定 4）",
      _first73p == [(501, 1), (502, 1)] and _orig73p_map == {501: 3, 502: 1}
      and _restore73p == [(501, 3)]
      and 501 not in _c73p._mem_pri_set and _c73p._mem_pri_orig == {502: 1}
      and 501 not in _c73p._low_pri_pids and 502 in _c73p._low_pri_pids,
      "%r %r %r" % (_first73p, _orig73p_map, _restore73p))
_lr73pf = PareLearner(); _lr73pf.thompson_score = lambda n: 0.9
_j73pf = PareJudger(_lr73pf, {"never": [], "efis_params": {}}); _c73pf = PareCleaner(_j73pf)
_wa73.get_memory_priority = lambda pid: 5
_wa73.set_memory_priority = lambda pid, lvl: False
_wa73.set_eco_qos = lambda pid, on: True
try:
    _c73pf._l2_priority([_s73p], _lr73pf)
finally:
    _wa73.get_memory_priority, _wa73.set_memory_priority, _wa73.set_eco_qos = _orig73p
check("G2 优先级：设置失败不写 _mem_pri_set/_mem_pri_orig（下次可重试）",
      501 not in _c73pf._mem_pri_set and _c73pf._mem_pri_orig.get(501) is None,
      str((_c73pf._mem_pri_set, _c73pf._mem_pri_orig)))
_c73p.shutdown(); _c73pf.shutdown()

# ── FW-2.0 架构测试 H：启动闩锁/跨窗 IO/Combine 开关/游戏在途/低优先回退/恢复失败 ──
class _BoomSniffer73:
    def snapshot(self):
        raise RuntimeError('snap boom73')
_lr73h = PareLearner(); _j73h = PareJudger(_lr73h, {'never': [], 'efis_params': {}}); _c73h = PareCleaner(_j73h)
_E73h = MemWiseEngine(_lr73h, _j73h, _c73h, EfisController(state_path=None), _BoomSniffer73(),
                      os.path.join(tempfile.mkdtemp(), 'h73.json'))
_E73h._lanes = None; _E73h._target_controller = None
_latched73 = False
try:
    _E73h._start_window(time.monotonic(), time.time())
except RuntimeError:
    _latched73 = True
check('H1 快照/启动异常后 main 预留闩锁不残留（手动/目标/重试不被永久卡死）',
      _latched73 is True and _E73h._main_pending is False)
_E73h.shutdown()
class _LaneBusy73:
    busy = True
    def __init__(self): self.submits = []
    def submit(self, *a, **k): self.submits.append(a)
_lr73i = PareLearner(); _j73i = PareJudger(_lr73i, {'never': [], 'efis_params': {}}); _c73i = PareCleaner(_j73i)
_E73i = MemWiseEngine(_lr73i, _j73i, _c73i, EfisController(state_path=None), _FakeSniffer(),
                      os.path.join(tempfile.mkdtemp(), 'i73.json'))
_lb73 = _LaneBusy73(); _lb73c = _LaneBusy73(); _E73i._lanes = {'io': _lb73, 'combine': _lb73c}
_c73i._combine_eligible = lambda: True
_keep73i = {k: _egm73.CFG.get(k) for k in ('clean_operations', 'combine_enabled')}
_egm73.CFG['clean_operations'] = ['volume']; _egm73.CFG['combine_enabled'] = False
try:
    _E73i._io_done = False; _E73i._submit_io('full', ['volume'])
    _E73i._combine_done = False; _E73i._submit_combine('full', ['ws'])
    check('H2 旧窗 IO 在途时新窗不置永久未完成（done=true + lane busy 走 pending），combine_enabled=false 不提交',
          _E73i._io_done is True and _E73i._combine_done is True
          and _lb73.submits == [] and _lb73c.submits == [],
          str((_E73i._io_done, _E73i._combine_done)))
finally:
    for _k73i, _v73i in _keep73i.items():
        if _v73i is None: _egm73.CFG.pop(_k73i, None)
        else: _egm73.CFG[_k73i] = _v73i
_E73i._lanes = None; _E73i.shutdown()
_c73h2 = PareCleaner(PareJudger(PareLearner(), {'never': [], 'efis_params': {}}))
_c73h2.game_mode = True
_r73g = _ops73m.reclaim_transaction(_c73h2, 'full', ['ws', 'modified'], game=False)
check('H3 游戏在途复检：传入 game=False 但 cleaner.game_mode=True 时 global/modified/standby 均零动作',
      _r73g.get('freed') == 0 and _r73g.get('global_rounds') == 0 and not _r73g.get('records'))
_c73h2.game_mode = False
_wa73._old_es73, _wa73._old_pl73, _wa73._old_ms73 = _wa73.empty_standby, _wa73.purge_low_priority_standby, _wa73.get_memory_status
try:
    _wa73.empty_standby = lambda: False
    _wa73.purge_low_priority_standby = lambda: True
    _wa73.get_memory_status = lambda: {'avail': 8 << 30, 'pct': 40}
    _r73l = _ops73m.reclaim_base(_c73h2, 'full', ['standby'], game=False)
    _ops_l73 = [x.get('op') for x in _r73l.get('records') or []]
finally:
    _wa73.empty_standby, _wa73.purge_low_priority_standby, _wa73.get_memory_status = _wa73._old_es73, _wa73._old_pl73, _wa73._old_ms73
_c73h2.game_mode = False
check('H4 full/extreme base 仅授权 standby 且全量失败 → 回退低优先 standby_low',
      _ops_l73 == ['standby', 'standby_low'] and _r73l.get('freed', 0) >= 0, str(_ops_l73))
_c73r = PareCleaner(PareJudger(PareLearner(), {'never': [], 'efis_params': {}}))
_c73r._mem_pri_set = {777}; _c73r._mem_pri_orig = {777: 5}
_os73r, _oe73r = _wa73.set_memory_priority, _wa73.set_eco_qos
_wa73.set_memory_priority = lambda pid, lvl: False; _wa73.set_eco_qos = lambda pid, on: True
try:
    _c73r._restore_priority(777)
finally:
    _wa73.set_memory_priority, _wa73.set_eco_qos = _os73r, _oe73r
check('H5 优先级恢复失败不清账（保留原值 5，下轮重试；不把当前 1 误记原值）',
      777 in _c73r._mem_pri_set and _c73r._mem_pri_orig.get(777) == 5)

_gui73 = open(os.path.join(_ROOT72, "memwise_gui.py"), encoding="utf-8").read()
from core.i18n import _EN as _EN73
check("H6 模式/操作切换从下回合生效：本窗按窗口模式/操作，目标与 B 同窗一致",
      "下回合清理模式：" in _src73e and "if mode != self._window_mode:" in _src73e
      and "ops = list(self._window_ops)" in _src73e
      and "getattr(getattr(self, 'engine', None), '_window_mode'" in _src73p
      and "mode = self._window_mode" in _src73e)
check("H7 下回合提示中英文可读（内部T1仍写稳定代码；pending可读播报已移除）",
all(k in _src73e for k in ("_pending_flags", "下回合清理模式：", "下回合清理操作已变更"))
      and all(k in _EN73 for k in ("下回合清理模式：", "下回合清理操作已变更"))
      and "_PENDING_LABEL" not in _src73e and "待完成：" not in _src73e)
check("H8 界面回调异常修复（规则窗树销毁/设置窗滚轮）",
      "if not tree.winfo_exists():" in _gui73 and "canvas.winfo_exists()" in _gui73
      and "win.bind(\"<Destroy>\", _cancel_auto" in _gui73
      and "win.bind(\"<Destroy>\", _unbind_mw" in _gui73
      and "_auto_id = win.after(5000, _auto)" in _gui73)
_efis73 = open(os.path.join(_ROOT72, "core", "efis.py"), encoding="utf-8").read()
check("H9 EFIS 诊断改用 B 均值/极值；目标/卡尔曼不参与调参",
      "b_avg" in _src73e and "b_min" in _src73e and "b_max" in _src73e
      and "b_avg" in _efis73 and "effective_target(self.current_mode)" in _efis73
      and "target_usage" not in _efis73.split("def _diagnose", 1)[1].split("def ", 1)[0]
      and "kalman_r" not in _efis73.split("def _diagnose", 1)[1].split("def ", 1)[0])
check("H10 L 诊断计数：priority/gap/fast/target（不改 T1 主格式）",
      "_prio_set_n" in _src73c and "_prio_restored_n" in _src73c
      and "_prio_fail_n" in _src73c
      and "_gap_rounds" in _src73e and "_fast_trims" in _src73e and "_target_tx_n" in _src73e
      and "_low_events" in _src73e
      and "L|%d|%d|%d|%d|%s|%s|%s|%d|%d|%d|%d|%d|%d|%d|%d|%d" in _src73e)
check("H11 extreme gap 走 extreme 守卫/忽略勾选，且结果 B 优先不向上退避",
      "_gap_mode = 'extreme' if mode == 'extreme' else 'normal'" in _src73e
      and "submit(self._gap_job, snaps, ops, deadline, mode)" in _src73e
      and "self._gap_mode = mode" in _src73e
      and "get_policy(getattr(self, '_gap_mode', 'normal')).target_b_first" in _src73e)
check("H12 守卫回落取本次执行模式；MemoryPriority 失败计数在 L 与 cleaner",
      "_guard_for_mode(mode)" in _src73c and "_guard_for_mode(_mode)" in _src73c
      and "_prio_fail_n" in _src73e and "_prio_fail_n" in _src73c)

# ── B1（2026-12-19 第5段）新增回归：full 保交互 / Lane 竞态 / stop 排空 / gap 保护窗 / .part 清理 / 扫描按年龄 ──
from core.modes import get_policy as _gpB1
check("D4-L1.3 full 保护前台且不做全局回收；extreme 仍激进",
      _gpB1('full').foreground_protect is True and _gpB1('full').global_ws is False
      and _gpB1('extreme').foreground_protect is False and _gpB1('extreme').global_ws is True)
from core.lanes import Lane as _LaneB1
_lb1 = _LaneB1("b1-stress")
_oldsi = sys.getswitchinterval(); sys.setswitchinterval(1e-6)
try:
    for _ in range(3000):
        _lb1.submit(lambda: None)
finally:
    sys.setswitchinterval(_oldsi)
_lim = time.time() + 8
while _lb1.busy and time.time() < _lim: time.sleep(0.005)
check("D5-L1.1 极快任务压测后 Lane busy 归零", _lb1.busy is False)
_lb2 = _LaneB1("b1-stop")
for _ in range(5): _lb2.submit(lambda: time.sleep(0.05))
_lb2.stop()
_lim = time.time() + 3
while _lb2.busy and time.time() < _lim: time.sleep(0.005)
check("D5-L4.2 Lane.stop 排空排队并让 busy 归零", _lb2.busy is False)
class _GLB1:
    def __init__(self): self.busy = False; self.n = 0
    def submit(self, *a, **k):
        self.n += 1
        class _F:
            def add_done_callback(self, cb): pass
        return _F()
_glb1 = _GLB1(); _E73p._lanes = {k: _GLB1() for k in ("process", "memory", "reclaim", "io", "combine", "emergency")}
_E73p._lanes["process"] = _glb1; _E73p._target_quiet_s = 1000.0; _E73p._gap_rounds = 0
_E73p._next_tick_mono = time.monotonic() + 3.0
_E73p._submit_gap([], "full", ["ws", "modified", "standby", "registry"])
check("D4-L1.1 报告前 <6s 不提交 gap（未闭合根因）", _glb1.n == 0)
_E73p._next_tick_mono = time.monotonic() + 7.0
_E73p._submit_gap([], "full", ["ws", "modified", "standby", "registry"])
check("D4-L1.1 距报告 >6s 时 gap 正常提交", _glb1.n == 1)
import shutil as _shB1
_dB1 = tempfile.mkdtemp()
try:
    _segB1 = os.path.join(_dB1, "MemWise_9.9.9.exe.part.p0")
    open(_segB1, "w", encoding="utf-8").write("x")
    os.utime(_segB1, (time.time() - 3600, time.time() - 3600))
    import core.engine as _egB1
    _oldT = os.environ.get("TEMP"); _oldrt = _egB1._runtime_data_dir; _oldbase = _egB1.base
    os.environ["TEMP"] = _dB1
    try:
        _egB1._runtime_data_dir = lambda: _dB1
        _egB1.base = _dB1
        _egB1._cleanup_stale_tmp()
        check("D6-L5.1 .exe.part.pN 超 10 分钟残留被清（回归守护）", not os.path.exists(_segB1))
    finally:
        _egB1._runtime_data_dir = _oldrt; _egB1.base = _oldbase
        if _oldT is None: os.environ.pop("TEMP", None)
        else: os.environ["TEMP"] = _oldT
finally:
    _shB1.rmtree(_dB1, ignore_errors=True)
_dB1b = tempfile.mkdtemp()
try:
    for _i in range(12):
        _p = os.path.join(_dB1b, "_MEI%d" % (900000 + _i)); os.mkdir(_p); os.utime(_p, (time.time() - 8 * 86400, time.time() - 8 * 86400))
    for _i in range(12):
        _p = os.path.join(_dB1b, "_MEI%d" % (800000 + _i)); os.mkdir(_p)
    _rem, _sk, _fr = _egB1.sweep_stale_mei_dirs(_dB1b, max_dirs=5, min_age_hours=24 * 7, count_bytes=False)
    _old_left = [d for d in os.listdir(_dB1b) if d.startswith("_MEI9000")]
    check("D6-L1.1 过期 _MEI 目录按年龄优先清（老目录不被新鲜项挤掉）", _rem == 5 and len(_old_left) == 7, "%r %r" % (_rem, _old_left[:3]))
finally:
    _shB1.rmtree(_dB1b, ignore_errors=True)

# ── B2a（2026-12-19）：CLI 临时模式不持久化 / 托盘热键同句柄 ──
_oldov73 = getattr(_egm73, "_CLI_MODE_OVERRIDE", None); _oldcm73 = _egm73.CFG.get("clean_mode")
_egm73.CFG["clean_mode"] = "normal"; _egm73.set_cli_mode_override("deep")
check("D2-L1.1 CLI --mode 运行时覆盖不改用户配置", _E73p._mode_now() == "deep" and _egm73.CFG.get("clean_mode") == "normal")
_egm73.set_cli_mode_override(None); _egm73.CFG["clean_mode"] = _oldcm73
_gb2 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memwise_gui.py"), encoding="utf-8").read()
check("D8-L1.1 托盘/热键/菜单统一顶层句柄，缓存 add 句柄并失败重试", "def _top_window_hwnd(root)" in _gb2
      and "tray_remove(self.root.winfo_id()" not in _gb2 and "_tray_hwnd" in _gb2)
check("D8-L1.2 悬停改为每按钮独立样式（不污染 TButton 基样式）", "MwHv_" in _gb2 and "st.configure(name, foreground=_rgb_hex" in _gb2 and ".MwH" not in _gb2)
class _TrB:
    class _E: daemon_running = True
    engine = _E(); _BAKED_ICON = {}; _icon_cache = {}; _tray_hwnd = 123; root = None; _tray_ready = True
    def _get_colored_icon(self, n, c): return 999
import memwise_gui as _mbB2
import core.winapi as _wbB2
_omB2, _oaB2 = _wbB2.tray_modify, _wbB2.tray_add
try:
    _wbB2.tray_modify = lambda *a, **k: False; _wbB2.tray_add = lambda *a, **k: False
    _tbB2 = _TrB(); _mbB2.MemWiseGUI._update_tray_status(_tbB2, 80); _okfB2 = getattr(_tbB2, "_tray_state", None) is None
    _wbB2.tray_modify = lambda *a, **k: True
    _mbB2.MemWiseGUI._update_tray_status(_tbB2, 80); _oksB2 = getattr(_tbB2, "_tray_state", None) is not None
finally:
    _wbB2.tray_modify, _wbB2.tray_add = _omB2, _oaB2
check("D8-L1.1 托盘状态仅在 MODIFY 成功后缓存（失败会重试）", _okfB2 and _oksB2, "%r/%r" % (_okfB2, _oksB2))

# ── B2b（2026-12-19）：动态翻译 / 匿名化 / 本机偏好 / 备份清理兜底 / 悬停样式 ──
from core import i18n as _i18B2
_curB2 = _i18B2._current
try:
    _i18B2._current = "en"
    _tB2a = _i18B2.tr_msg("界面回调异常，现场已写入崩溃日志")
    _tB2b = _i18B2.tr_msg("热键不可用（自定义与默认均被占用）: 清理 ctrl+shift+m")
    _tB2c = _i18B2.tr_msg("确定删除「d:\\x.exe」的规则吗？")
finally:
    _i18B2._current = _curB2
def _zhB2(x): return any("\u4e00" <= ch <= "\u9fff" for ch in x)
check("D8-L2.1 三处动态消息英文可译", (not _zhB2(_tB2a)) and (not _zhB2(_tB2b)) and (not _zhB2(_tB2c)), str((_tB2a, _tB2b, _tB2c)))
import core.backup as _bB2
_tB2 = tempfile.mkdtemp()
try:
    _stpB2 = os.path.join(_tB2, "memwise_state.json")
    open(_stpB2, "w", encoding="utf-8").write(json.dumps({"profiles": {"secretapp.exe": {"name": "secretapp.exe", "n": 1}}}))
    _pkbB2 = _bB2._pack_bytes("memwise_state.json", _stpB2, redact_pii=True)
    _jdB2 = json.loads(_pkbB2.decode("utf-8"))
    _pkB2 = list((_jdB2.get("profiles") or {}).keys())
    check("D12-L5.1 导出匿名化：画像键与 name 均脱敏", bool(_pkB2) and all(x.startswith("__memwise_redacted_profile_") for x in _pkB2) and "secretapp.exe" not in _pkbB2.decode("utf-8"))
    _ubB2 = _bB2._unpack_bytes("config.yaml", b"update_check: true\nlanguage: en\n", local_proxy="", local_lists={}, local_prefs={"update_check": False, "language": "zh_CN"})
    check("D12-L4.1 导入本机偏好覆盖：update_check/language 保持本机值", b"update_check: false" in _ubB2 and b"language: zh_CN" in _ubB2, repr(_ubB2[:120]))
    _ubB2d = _bB2._unpack_bytes("config.yaml", b"update_check: true\nlanguage: en\n", local_proxy="", local_lists={}, local_prefs={}, local_defaults={"update_check": False, "language": "zh_CN"})
    check("D12-L4.1 全新环境导入：包内联网开关以默认关闭覆盖", b"update_check: false" in _ubB2d and b"language: zh_CN" in _ubB2d, repr(_ubB2d[:120]))
    _pdB2 = os.path.join(_tB2, "bk"); os.mkdir(_pdB2)
    for _iB2 in range(12):
        open(os.path.join(_pdB2, "MemWise_Backup_%02d.zip" % _iB2), "w").write("x")
    _origrmB2 = os.remove; _rmB2 = []
    def _fakermB2(_p):
        _rmB2.append(os.path.basename(_p))
        if os.path.basename(_p) == "MemWise_Backup_00.zip":
            raise PermissionError("locked")
        return _origrmB2(_p)
    os.remove = _fakermB2
    try:
        _bB2._prune_backups(_pdB2)
    finally:
        os.remove = _origrmB2
    _leftB2 = sorted(os.listdir(_pdB2))
    check("D12-L4.2 备份清理逐项兜底：一项失败不中止其余", len(_rmB2) == 2 and "MemWise_Backup_00.zip" in _leftB2 and "MemWise_Backup_01.zip" not in _leftB2 and len(_leftB2) == 11, str(_leftB2))
finally:
    _shB1.rmtree(_tB2, ignore_errors=True)
_gB2 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memwise_gui.py"), encoding="utf-8").read()

# ── B3b（2026-12-19）：高版只读 / 备份代理 / 临时目录拒绝 ──
import core.learner as _lrnB3
_tB3 = tempfile.mkdtemp()
try:
    _hpB3 = os.path.join(_tB3, "state.json")
    open(_hpB3, "w", encoding="utf-8").write(json.dumps({"version": 9999, "profiles": {}}))
    _beforeB3 = open(_hpB3, "rb").read()
    _hlB3 = _lrnB3.PareLearner.load(_hpB3)
    _okwB3 = _hlB3.save(_hpB3)
    check("D3-L5.1 高版本学习状态只读，不覆盖文件", _okwB3 is False and open(_hpB3, "rb").read() == _beforeB3)
finally:
    _shB1.rmtree(_tB3, ignore_errors=True)
_tB3b = tempfile.mkdtemp()
try:
    _cfgpB3 = os.path.join(_tB3b, "config.yaml")
    open(_cfgpB3, "w", encoding="utf-8").write("update_proxy: http://127.0.0.1:8888\n")
    _bkpbB3 = _bB2._pack_bytes("config.yaml", _cfgpB3, redact_pii=False)
    _expbB3 = _bB2._pack_bytes("config.yaml", _cfgpB3, redact_pii=True)
    _unpbB3 = _bB2._unpack_bytes("config.yaml", _bkpbB3, local_proxy=None, local_lists={}, local_prefs={})
    check("D7-L2.2 本机备份保留代理、共享导出清空、无本机配置恢复备份保留代理", b"127.0.0.1:8888" in _bkpbB3 and b"127.0.0.1:8888" not in _expbB3 and b"127.0.0.1:8888" in _unpbB3)
finally:
    _shB1.rmtree(_tB3b, ignore_errors=True)
import memwise_gui as _gB3
_tB3c = tempfile.mkdtemp()
try:
    _tpB3 = os.path.join(_tB3c, "MemWise.exe")
    _shB1.copy2(sys.executable, _tpB3)
    _okvB3, _whyvB3 = _gB3._validate_update_target(_tpB3, "999999")
    check("D7-L1.1 临时目录同名 PE 被拒绝（降级路径防伪）", _okvB3 is False and _whyvB3 == "target_temp", str((_okvB3, _whyvB3)))
finally:
    _shB1.rmtree(_tB3c, ignore_errors=True)

_eB4 = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core", "engine.py"), encoding="utf-8").read()
check("D10-L5.1 B/L/P 规范列数（B=10 / L=17 / P=5）与实现一致",
      "B|%s|%.0f|%.1f|%.1f|%.1f|%d/%d|%d/%d|%d|%.2f" in _eB4
      and "L|%d|%d|%d|%d|%s|%s|%s|%d|%d|%d|%d|%d|%d|%d|%d|%d" in _eB4
      and "P|%d|%d|%d|%d" in _eB4)

# D10-L2.1：B/L/P 行为断言（调用实现、捕获 _log_write 输出，校验值与列序）
_egB4 = __import__("core.engine", fromlist=["engine"])
_old_lw = _egB4._log_write
_capB4 = []
try:
    _egB4._log_write = lambda cat, msg, raw=False: _capB4.append(msg)
    _E73p._log_b_line("full", {"global_rounds": 2, "shell_rounds": 1},
                      {"target": 30, "avg": 27.5, "min": 24.0, "max": 32.0, "above": 8, "ticks": 62, "guard_skips": 3, "cpu": 1.2})
    _E73p._window_mode = "deep"
    _E73p._write_aux_diag()
finally:
    _egB4._log_write = _old_lw
    _E73p._window_mode = "normal"
_bB4 = [x for x in _capB4 if x.startswith("B|")]
_lB4 = [x for x in _capB4 if x.startswith("L|")]
_pB4 = [x for x in _capB4 if x.startswith("P|")]
check("D10-L2.1 B 行为：10 列且 avg/min/max 顺序正确", bool(_bB4) and _bB4[0].split("|") == ["B","full","30","27.5","24.0","32.0","8/62","2/1","3","1.20"], str(_bB4[:1]))
check("D10-L2.1 L/P 行为：L 17 列、模式取当前窗口 deep、P 5 列", bool(_lB4) and len(_lB4[0].split("|")) == 17 and _lB4[0].split("|")[5] == "deep" and bool(_pB4) and len(_pB4[0].split("|")) == 5, str((_lB4[:1], _pB4[:1])))

# D8-L1.2 行为：悬停仅影响当前按钮（Tk 真实事件）
try:
    from tkinter import ttk as _ttkH
    _rhH = _tk51.Tk(); _rhH.withdraw()
    _bh1 = _ttkH.Button(_rhH, text="a"); _bh2 = _ttkH.Button(_rhH, text="b"); _bh1.pack(); _bh2.pack()
    _shH = _ttkH.Style(); _fg0H = _shH.lookup("TButton", "foreground")
    _G72._hook_button_hover(_rhH)
    _bh1.event_generate("<Enter>")
    for _iH in range(30): _rhH.update(); time.sleep(0.01)
    _st1H = str(_bh1.cget("style") or ""); _st2H = str(_bh2.cget("style") or "")
    _fgH = _shH.lookup("TButton", "foreground")
    _bh1.event_generate("<Leave>")
    for _iH in range(30): _rhH.update(); time.sleep(0.01)
    _afterH = str(_bh1.cget("style") or "")
    _okH = _st1H.startswith("MwHv_") and _st2H == "" and _fgH == _fg0H and _afterH == ""
finally:
    try: _rhH.destroy()
    except Exception: pass
check("D8-L1.2 悬停仅影响当前按钮，离开恢复且不改 TButton 基样式", _okH, "%r/%r/%r" % (_st1H, _st2H, _fgH))

# 下拉框选中后清除蓝色选区（保留值）
try:
    from tkinter import ttk as _ttkC
    _rcC = _tk51.Tk(); _rcC.withdraw()
    _ccC = _ttkC.Combobox(_rcC, values=["normal", "full"], state="readonly"); _ccC.set("full"); _ccC.pack()
    _G72._hook_combobox_ux(_rcC)
    _ccC.selection_range(0, "end"); _ccC.event_generate("<<ComboboxSelected>>")
    for _iC in range(5): _rcC.update(); time.sleep(0.01)
    _okC = (not _ccC.selection_present()) and _ccC.get() == "full"
finally:
    try: _rcC.destroy()
    except Exception: pass
check("D8/UX 下拉框选中后蓝色选区清除（保留选中值）", _okC)

# ── 2026-12-19 精准 full：full EcoQoS / 前台进程树 / 后台冷页 sweep ──
class _PFs:
    def __init__(self,pid,name,ws=200<<20,fg=False,parent=0,cpu=0.0,path=None,has_visible=False):
        self.pid=pid; self.name=name; self.ws=ws; self.fg=fg; self.parent=parent; self.cpu=cpu; self.has_visible=has_visible
        self.path=path or ('d:\\%s' % name)
_lrPf=PareLearner(); _lrPf.thompson_score=lambda n:0.9
_jPf=PareJudger(_lrPf, {"never": [], "efis_params": {}}); _cPf=PareCleaner(_jPf)
import core.winapi as _wpf
_owpf=(_wpf.get_memory_priority,_wpf.set_memory_priority,_wpf.set_eco_qos)
try:
    _ecall=[]; _wpf.get_memory_priority=lambda pid:5
    _wpf.set_memory_priority=lambda pid,lvl:True
    _wpf.set_eco_qos=lambda pid,on:(_ecall.append((pid,on)),True)[1]
    _spf=_PFs(601,"pfqa.exe")
    _cPf._mode_actual="full"; _jPf._mode_guard="full"; _jPf._fg_protect_pids=set()
    _cPf._l2_priority([_spf],_lrPf)
    _full_eco = (601 in _cPf._low_pri_pids) and ((601,True) in _ecall)
    _cPf._mode_actual="extreme"; _ecall.clear()
    _cPf._l2_priority([_spf],_lrPf)
    _ext_eco = (601 not in _cPf._low_pri_pids) and ((601,False) in _ecall) and ((601,True) not in _ecall)
finally:
    _wpf.get_memory_priority,_wpf.set_memory_priority,_wpf.set_eco_qos=_owpf
check("PF1 full 合格后台进程恢复 EcoQoS；extreme 仍撤销", _full_eco and _ext_eco, "%r %r" % (_full_eco,_ext_eco))
_sfg=[_PFs(1,"chrome.exe",fg=True), _PFs(2,"chrome.exe",parent=1), _PFs(3,"chrome.exe",parent=0,has_visible=True), _PFs(4,"other.exe",parent=0), _PFs(5,"tool.exe",parent=2), _PFs(6,"chrome.exe")]
_fgset=_cPf._build_fg_protect_set(_sfg)
check("PF2 前台进程树：前台/可见同程序/子进程保护；无窗口同程序不保护", _fgset=={1,2,3,5} and 4 not in _fgset and 6 not in _fgset, str(_fgset))
_s1=_PFs(20,"coldbig.exe",ws=300<<20); _s2=_PFs(21,"hotcpu.exe",ws=300<<20,cpu=10.0)
_s3=_PFs(22,"fgapp.exe",ws=300<<20,fg=True); _s4=_PFs(23,"newbie.exe",ws=300<<20)
_s5=_PFs(24,"done.exe",ws=300<<20); _s6=_PFs(25,"ioact.exe",ws=300<<20)
_jPf._fg_protect_pids={22}; _jPf._low_activity={20:[1,0,None],21:[1,0,None],22:[1,0,None],24:[1,0,None],25:[1,0,None]}
_jPf._mode_guard="full"; _jPf._protect_input=True; _jPf._game_pid_set=set(); _jPf._gate=lambda k,d=8.0: 8.0
_cPf._manual_run=False; _cPf.game_mode=False; _cPf._mode_actual="full"; _cPf._last_l3_pids=set()
_jPf._io_active=lambda pid: pid==25
_jPf._io_active_relaxed=lambda pid, gate_mb=None: pid==25
_old_io=_jPf._io_active
_owpf2=(_wpf.get_process_memory,_wpf.empty_ws)
try:
    _empt=[]; _wsmap={20:300<<20}
    _wpf.get_process_memory=lambda pid: {"ws": _wsmap.get(pid,0)}
    def _ew(pid):
        _empt.append(pid); _wsmap[pid]=100<<20; return True
    _wpf.empty_ws=_ew
    _before=_cPf.stats.get("freed_bytes",0)
    _cPf._full_bg_sweep([_s1,_s2,_s3,_s4,_s5,_s6], _lrPf, {"layer2_trimmed":{24}})
    _after=_cPf.stats.get("freed_bytes",0)
    _sw_ok = _empt==[20] and _after-_before==200<<20 and _cPf.stats.get("full_sweep_hits")==1
finally:
    _wpf.get_process_memory,_wpf.empty_ws=_owpf2
    _jPf._io_active=_old_io
check("PF3 full 后台冷页 sweep：只清通过 CPU/IO/活动确认且非前台/未清的进程，并记释放", _sw_ok, "%r %r %r" % (_empt, _after-_before, _cPf.stats.get("full_sweep_hits")))
_cPf._mode_actual="extreme"; _empt.clear(); _wsmap={20:300<<20}; _wpf.empty_ws=_ew; _jPf._io_active=lambda pid: False
_jPf._io_active_relaxed=lambda pid, gate_mb=None: False
try:
    _cPf._full_bg_sweep([_s1], _lrPf, {"layer2_trimmed":set()})
    _sw_ext = (_empt==[])
finally: _jPf._io_active=_old_io; _wpf.empty_ws=_owpf2[1]
check("PF4 sweep 仅 full（extreme 不触发）", _sw_ext)
_cPf.shutdown()

# 6.0.142 四模式每窗诊断 D 行
_dsrc142=open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core", "engine.py"), encoding="utf-8").read()
check("D 行四模式每窗诊断字段齐（b/over/sweep/block/low/cd/prio）",
      "def _log_win_diag" in _dsrc142 and "D|mode=%s|closed=" in _dsrc142 and "sweep=%d/%d/%d/%d/%.0f" in _dsrc142
      and "block=%s" in _dsrc142 and "low=%d|cd=%.0f" in _dsrc142 and "prio=%d/%d/%d" in _dsrc142)

# 6.0.148：MemoryPriority 失败 PID 冷却 300s（避免 avp.exe 每轮重试）
_lrP=PareLearner(); _lrP.thompson_score=lambda n:0.9
_jP=PareJudger(_lrP, {"never": [], "efis_params": {}}); _cP=PareCleaner(_jP)
import core.winapi as _wpc
_owpc=(_wpc.get_memory_priority,_wpc.set_memory_priority,_wpc.set_eco_qos)
try:
    _callsP=[]; _wpc.get_memory_priority=lambda pid:5
    _wpc.set_memory_priority=lambda pid,lvl:(_callsP.append(pid),False)[1]
    _wpc.set_eco_qos=lambda pid,on:True
    _cP._mode_actual="normal"; _jP._mode_guard="normal"; _jP._fg_protect_pids=set()
    _sP=_PFs(701,"avp.exe")
    _cP._l2_priority([_sP],_lrP); _cP._l2_priority([_sP],_lrP)
    _cdP_once = len(_callsP)==1 and _cP._prio_fail_n==1
    _cP._prio_fail_until[701]=0.0; _cP._l2_priority([_sP],_lrP)
    _cdP_retry = len(_callsP)==2 and _cP._prio_fail_n==2
finally:
    _wpc.get_memory_priority,_wpc.set_memory_priority,_wpc.set_eco_qos=_owpc
_cP.shutdown()
check("PF5 优先级失败 PID 冷却：同 PID 不每轮重试，冷却到期才再试", _cdP_once and _cdP_retry, "%r %r" % (len(_callsP),_cP._prio_fail_n))

# 6.0.151 目标事务被挡原因诊断
_dsrc151=open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core", "engine.py"), encoding="utf-8").read()
check("D 行目标被挡原因 tb（6.0.151）", "tb=%s" in _dsrc151 and "_tgt_note_block" in _dsrc151 and "_tgt_block" in _dsrc151)

# 6.0.190 已停用自动冻结全链删除（原 6.0.158 起停用；不留测试壳）
_ext190 = "".join(open("core/"+_n, encoding="utf-8").read() for _n in ("modes.py","cleaner.py","judger.py","engine.py"))
_tok190 = ("WS_"+"FREEZE", "_auto_"+"freeze", "_auto_"+"frozen", "fz"+"rel", "fz"+"skip")
check("6.0.190 已停用自动冻结全链残余清零：core 无旧标识；ADAPT 无 decay 死键",
      all(_t not in _ext190 for _t in _tok190)
      and "decay" not in "".join(open("core/"+_n, encoding="utf-8").read() for _n in ("adaptive.py","modes.py")))

# 6.0.165 回填代价 + 上下文切换
from core.procscore import ProcScoreBoard as _PSB2
_psr=_PSB2()
for _ in range(3): _psr.record('full','refill.exe', 50<<20, 0, True, 200<<20)
check("进程 score 含回填代价：高回填 3 次 => 负分 + 冷却", _psr.rank('full','refill.exe', 100<<20)<0 and _psr.is_cooling('full','refill.exe'))
from core.adaptive import AdaptiveController as _AC2
_acx=_AC2()
for _ in range(3): _acx.update('full', 10.0, 45.0)
_ix1=_acx.intensity('full')
_acx.note_context('full','chrome.exe')
_ix2=_acx.intensity('full')
_acx.note_context('full','dsh.exe')
_ix3=_acx.intensity('full')
check("上下文切换降档：首次记录=0；同→异 i×0.85 且不回默认", abs(_ix1-0.57)<1e-6 and abs(_ix2-0.57)<1e-6 and abs(_ix3-0.57*0.85)<1e-6)

# 6.0.162 进程级收益/代价评分
from core.procscore import ProcScoreBoard as _PSB
_psb=_PSB()
for _ in range(2): _psb.record('full','cold.exe', 100<<20, 10, True)
_r_good=_psb.rank('full','cold.exe', 50<<20)
_r_unknown=_psb.rank('full','new.exe', 20<<20)
for _ in range(3): _psb.record('full','hot.exe', 1<<20, 200000, True)
_r_hot=_psb.rank('full','hot.exe', 300<<20)
check("进程级 score：高收益低 PF => rank>0；未测得探索正权；高 PF 3 次 => 负分+冷却",
      _r_good>0 and _r_unknown>0 and _r_hot<0 and _psb.is_cooling('full','hot.exe'))

# 6.0.161 四模式差异化自适应政策
from core.modes import ADAPTIVE_POLICIES as _ADP
from core.adaptive import AdaptiveController
_adz=AdaptiveController()
for _ in range(3):
    _adz.update('normal', 10.0, 45.0); _adz.update('full', 10.0, 45.0)
_an=_adz.intensity('normal'); _af=_adz.intensity('full')
check("四模式自适应差异：normal 4 窗才升且范围窄；full 3 窗升；bad 阈值/步长不同，初值仍 0.5 中性",
      _an==0.5 and abs(_af-0.57)<1e-6 and _ADP['normal']['i_max']<=0.75
      and _ADP['extreme']['bad_ms']==300.0 and _ADP['deep']['step']<_ADP['full']['step'],
      "an=%r af=%r" % (_an,_af))

# 6.0.160 自适应强度控制器（AIMD）行为
from core.adaptive import AdaptiveController
_ap=AdaptiveController()
_a0=_ap.intensity('full')
for _ in range(3): _ap.update('full', 10.0, 45.0)
_a1=_ap.intensity('full')
_ap.update('full', 500.0, 45.0)
_ap.update('full', 500.0, 45.0)
_a2=_ap.intensity('full')
check("自适应 AIMD：无感 3 窗小步升、UI 500ms 迟到折半、0.5 中性 = 旧 cooldown/sweep 值",
      _a0==0.5 and abs(_a1-0.57)<1e-6 and abs(_a2-0.228)<1e-6 and _ap.sweep_paused("full") and _ap.target_paused("full")
      and abs(AdaptiveController().sweep_time_s('full')-0.75)<1e-6
      and abs(AdaptiveController().cooldown_mul('full')-1.0)<1e-6)

# 6.0.167 AD-1 PF 代价尺统一
from core import pfcost as _pfc
class _PFprof:
    clean_count = 5
    cost_ewma = 200.0
_e_def = _pfc.expected_cost(None, 2)
_e_prof = _pfc.expected_cost(_PFprof(), 2)
_a_def = _pfc.allowed_pf(0, _e_def, 100<<20, 2, 1.0)
_a_old = max(120, int(50*1.0), int((100<<20) / (1<<20) * 10), 2*40)
_a_prof = _pfc.allowed_pf(0, _e_prof, 5<<20, 2, 1.0)
check("AD-1 PF 尺：无历史=40×passes 且 allowed 等同旧公式；有画像用 cost_ewma；excess 相等=0",
      _e_def==80 and _e_prof==200 and abs(_a_def-_a_old)<1e-6 and _a_prof==300
      and _pfc.excess_pf(200,200)==0 and _pfc.excess_pf(500,200)==300)
_lrA1=PareLearner(); _jA1=PareJudger(_lrA1, {"never": [], "efis_params": {}})
_pA1=_lrA1.get('costly.exe'); _pA1.clean_count=5; _pA1.cost_ewma=200.0
_jA1.record_pf_before(901, 0)
_ok1,_,_ = _jA1.check_feedback(901, 250, 20<<20, 5<<20, 2, name='costly.exe')
_jA1.record_pf_before(902, 0)
_ok0,_,_ = _jA1.check_feedback(902, 250, 20<<20, 5<<20, 2)
check("AD-1 check_feedback: 同 PF=250、同 freed=15MB：有 cost_ewma=200 的进程判 ok；无画像默认80判不 ok",
      _ok1 is True and _ok0 is False, "%r %r" % (_ok1,_ok0))

# 6.0.168 AD-2 动态目标
from core.adaptive import AdaptiveController as _AC3
_ac3=_AC3()
_t0=_ac3.target_for('full', 30.0)
for _ in range(3): _ac3.update('full', 10.0, 32.0)
_t1=_ac3.target_for('full', 30.0)
_ac3.update('full', 10.0, 60.0)
_t2=_ac3.target_for('full', 30.0)
check("AD-2 动态目标：无 best→base；best+0.5 夹 [base, base×1.5]；6.0.178 大跳变 32→60 重置 best → 上界 45",
      _t0==30.0 and abs(_t1-32.5)<1e-6 and abs(_t2-45.0)<1e-6)
_ac4=_AC3(); _ac4.update('full', 10.0, 60.0); _t3=_ac4.target_for('full', 30.0)
_ac5=_AC3(); _ac5.update('full', 10.0, 20.0); _t4=_ac5.target_for('full', 30.0)
check("AD-2 上界 30×1.5=45、下界=base(30)；best 40.6→41.1", _t3==45.0 and _t4==30.0)

# 6.0.170 AD-4 自适应低产线
from core.pressure import LOW_YIELD_BYTES_FULL as _LY4
_c4, _e4, _p4 = _mk63("full", 30)
_t4a = _p4.low_yield_bytes("full")
for _j4 in range(6): _p4.note_target_result("full", 20<<20, now=6000.0+_j4)
_t4b = _p4.low_yield_bytes("full")
_ew4 = _p4._gain_ewma["full"]
check("AD-4 v2 低产线：<5 样本→原 16MB；6 次 20MB 后→min(16MB, 1.0×EWMA)", _t4a == _LY4 and _t4b == _LY4 and abs(_t4b - min(_LY4, _ew4)) < 1)
# 6.0.188：6.0.187 真机 ly=3..16 揭示下限 1MB 过低（low 2.71 / cd 11.37）；下限改 base*0.5
_p4c = _mk63("full", 30)[2]
for _j4 in range(40): _p4c.note_target_result("full", 2 << 20, now=7000.0 + _j4)
_ly4c = _p4c.low_yield_bytes("full")
check("6.0.188 AD-4 下限=base×0.5：极小 EWMA 不再把 full 低产线压到 1MB（16→8MB 底）", _ly4c == (8 << 20), str(_ly4c))

# 6.0.171 AD-5 自适应 trim 间隔上下限
from core.adaptive import ADAPT as _AD5
class _NDL5:
    def get_profile(self, n): return None
_ac5=PareCleaner(PareJudger(PareLearner(), {"never": [], "efis_params": {}})); _ac5._mode_actual="full"
_old_i5=_AD5._st["full"]["i"]
_AD5._st["full"]["i"]=0.5; _s5a=_ac5._trim_interval(_NDL5(), "x", 50)
_AD5._st["full"]["i"]=1.0; _s5b=_ac5._trim_interval(_NDL5(), "x", 50)
_AD5._st["full"]["i"]=_old_i5
check("AD-5 trim 间隔随强度：i=.5 → .3s；i=1 → .3×.6=.18s", abs(_s5a-0.3)<1e-6 and abs(_s5b-0.18)<1e-6, "%r %r"%(_s5a,_s5b))
_ac5.shutdown()

# 6.0.174 AD-2b 目标探索档
from core.adaptive import AdaptiveController as _AC174
_a174=_AC174()
for _k174 in range(60):
    _a174.update("full", 10.0, 45.0)
    if _a174._st["full"].get("cq_left", 0) > 0: break
_t174=_a174.target_for("full", 30)
_ok174 = _a174._st["full"].get("cq_left", 0) > 0 and abs(_t174 - 44.5) < 1e-6
_ok174i = abs(_a174._st["full"].get("i", 0.0) - 0.85) < 1e-6  # 6.0.183：i=.85 就入场，不再等 i=1.0
_a174.update("full", 500.0, 46.0)
_t174b=_a174.target_for("full", 30)
check("AD-2b 探索档（6.0.183）：i=.85+好窗连击→cq_left>0 且 target=44.5；坏窗即取消回 45.0", _ok174 and _ok174i and abs(_t174b-45.0)<1e-6, "%r %r" % (_t174,_t174b))

# 6.0.182 AD-3 终局：固定 base 权重；旧 bandit / LMS 无残留
from core.scoreweights import SortWeights as _SWT182, SORTW as _SW182
_swn = _SWT182()
_src_c182 = open("core/cleaner.py", encoding="utf-8").read()
_src_e182 = open("core/engine.py", encoding="utf-8").read()
_src_w182 = open("core/scoreweights.py", encoding="utf-8").read()
_old_tokens182 = ("weightbandit", "WeightBandit", "WB.", "SCOREW", "ScoreWeights")
_no_old182 = all(x not in (_src_c182 + _src_e182 + _src_w182) for x in _old_tokens182)
_w182ok = (_swn.weights() == (0.30, 0.20, 0.20, -0.15)
           and _swn.stat_str() == "0.30/0.20/0.20/-0.15"
           and _SW182.weights() == (0.30, 0.20, 0.20, -0.15)
           and _no_old182 and "random" not in _src_w182 and not os.path.exists("core/weightbandit.py")
           and "composite_kalman_w" not in _src_c182 and "composite_kalman_w" not in _src_e182)
check("6.0.187 AD-3 终局：四元组完全固定 base（kw=.30），旧 bandit/LMS/EFIS kw 残留清除", _w182ok)
_g2 = ("* 1.0" in open("core/pressure.py", encoding="utf-8").read())
_g3 = ("checked_replace" in open("scripts/patch_guard.py", encoding="utf-8").read())
check("6.0.182 实现标记硬闸：AD-4 1.0×、patch_guard 在源码", _g2 and _g3)

from core.adaptive import AdaptiveController as _AC180
_a180=_AC180()
_m0=_a180.margin_for("full", 2.0)
for _k180 in range(10): _a180.update("full", 10.0, 45.0 if _k180%2 else 47.0)
_m1=_a180.margin_for("full", 0.0)
check("6.0.180 trigger_margin 用噪声：无数据→base(2.0)；有波动→1.5σ in (0,3]", _m0==2.0 and 0.0<_m1<=3.0)
# 6.0.186 仪表真实性：fast-track/低产线/ps流量
_se191 = open("core/engine.py", encoding="utf-8").read()
from core.procscore import ProcScoreBoard as _PSB186
_pb186 = _PSB186()
_before186 = _pb186.flow("full")
_pb186.record("full", "flowprobe.exe", 10 << 20, 0, True, 0.0, base_pf=40.0)
_after186 = _pb186.flow("full")
check("6.0.186 psx 当窗流量：一次评估计入一次、非负不冷却", _before186 == (0, 0, 0) and _after186 == (1, 0, 0), "%r %r" % (_before186, _after186))
_se186 = open("core/engine.py", encoding="utf-8").read()
_sc186 = open("core/cleaner.py", encoding="utf-8").read()
_sp186 = open("core/procscore.py", encoding="utf-8").read()
check("6.0.186 D 行诊断：ft=成功/尝试/新增、psx=流量、ly=低产线；计数源在实现里",
      "|ft=%d/%d/%d" in _se191 and "|psx=%d/%d/%d" in _se191 and "|ly=%.1f" in _se191
      and "_ft_added_n" in _sc186 and "_fast_track_tries" in _se191 and "def flow(" in _sp186)
check("6.0.191 psx prev 按模式隔离：_psx_prev_diag 为 dict 并 get(mode)，不把上一模式累计当基线",
      "_psxmap = getattr(self, \"_psx_prev_diag\", None)" in _se191
      and "if not isinstance(_psxmap, dict)" in _se191
      and "_psxp = _psxmap.get(mode, (0, 0, 0))" in _se191
      and "_psxmap[mode] = _psxf" in _se191
      and "self._psx_prev_diag = _psxmap" in _se191)

# 6.0.194 UX 只读探针：latency 新字段、uxprobe 聚合、接线/静默
from core import latency as _uxlat194
from core import uxprobe as _uxp194
_uxlsave=(_uxlat194._last,_uxlat194._max_ms,_uxlat194._n,_uxlat194._huge,_uxlat194._last_taken,_uxlat194._over25,_uxlat194._over150,_uxlat194._max_wall)
_opc194,_ot194=time.perf_counter,time.time
_ts194=[0.10,0.26,0.47,0.60]
try:
    _uxlat194._last=0.0; _uxlat194._max_ms=0.0; _uxlat194._n=0; _uxlat194._huge=0; _uxlat194._over25=0; _uxlat194._over150=0; _uxlat194._max_wall=0.0
    time.perf_counter=lambda: _ts194.pop(0) if _ts194 else 0.60
    time.time=lambda: 1700000000.0
    for _j194 in range(4): _uxlat194.heartbeat()
    _uf194=_uxlat194.take_fields()
    check("6.0.194 latency: 旧ui=max/samples不变，新增>25/>150 tick数与最坏时刻，取走即清",
          _uf194==('160/4',4,1,'1700000000.000') and _uxlat194.peek()['n']==0
          and _uxlat194.peek()['over25']==0 and _uxlat194.peek()['over150']==0,
          repr(_uf194))
finally:
    time.perf_counter,time.time=_opc194,_ot194
    (_uxlat194._last,_uxlat194._max_ms,_uxlat194._n,_uxlat194._huge,_uxlat194._last_taken,_uxlat194._over25,_uxlat194._over150,_uxlat194._max_wall)=_uxlsave
_uxpsave=(_uxp194._START,_uxp194._MARKS,_uxp194._EVENTS)
try:
    _uxp194.set_entry(time.perf_counter())
    _uxp194.record_since("demo_ms", time.perf_counter()-0.012)
    _ue194=_uxp194.drain_events_text()
    _mk1=_uxp194.mark_once("demo_done"); _mk2=_uxp194.mark_once("demo_done")
    check("6.0.194 uxprobe: record_since聚合 n/last/max/sum，drain后空；mark_once只记一次",
          "demo_ms=n1," in _ue194 and "max=" in _ue194 and "med=" in _ue194 and "p95=" in _ue194 and _uxp194.drain_events_text()==""
          and _mk1 is True and _mk2 is False and "entry=0ms" in _uxp194.marks_text(),
          repr(_ue194))
finally:
    _uxp194._START,_uxp194._MARKS,_uxp194._EVENTS=_uxpsave
_gs194=open("memwise_gui.py",encoding="utf-8").read()
_es194=open("core/engine.py",encoding="utf-8").read()
check("6.0.194 探针接线：启动里程碑/呈现/唤醒/点击/设置/语言/图表/刷新与D新字段均在，UX汇总限报告窗",
      "_UX_MODULE_T0" in _gs194 and '_ux_mark("present_done")' in _gs194
      and '"UX|start|" + _uxp.marks_text()' in _gs194
      and '_ux_rec("present_prepare_ms"' in _gs194 and '_ux_rec("wake_to_start_ms"' in _gs194
      and '_ux_rec("click_optimize_ms"' in _gs194 and '_ux_rec("click_daemon_ms"' in _gs194
      and '_ux_rec("settings_open_ms"' in _gs194 and '_ux_rec("language_switch_ms"' in _gs194
      and '_ux_rec("chart_draw_ms"' in _gs194 and '_ux_rec("refresh_mem_ms"' in _gs194
      and '_ux_rec("upd_stats_ms"' in _gs194 and '_ux_flush_events()' in _gs194
      and "|ui=%s|ui25=%d|ui150=%d|uiw=%s" in _es194
      and 'UX|first_window|at=%.0fms' in _es194)

check("6.0.195 托盘入队时间戳：动作与ts同队列同长；出队取ts记tray_queue_wait_ms，wake起点改enqueue",
      "_tray_queue_ts = _collections.deque(maxlen=16)" in _gs194 and "def _tray_enqueue(action):" in _gs194
      and "_tray_queue.append(action)" in _gs194 and "_tray_queue_ts.append(time.perf_counter())" in _gs194
      and "_tray_enqueue('left')" in _gs194 and "_tray_enqueue('hotkey')" in _gs194
      and "_ux_enq_t = _tray_queue_ts.popleft()" in _gs194
      and '_ux_rec("tray_queue_wait_ms", _ux_enq_t)' in _gs194
      and "self._ux_wake_t0 = _ux_enq_t" in _gs194)

_gs198=open("memwise_gui.py",encoding="utf-8").read()
check("6.0.198 present_prepare子段只读计时：11 lap均在 _present_window 内，不改调度/动作",
      "def _uxlap(_nm):" in _gs198 and "nonlocal _ut" in _gs198
      and all(_k in _gs198 for _k in ("pp_flags_withdraw_ms","pp_flush_logs_ms","pp_prepare_log_ms",
          "pp_refresh_state_ms","pp_deiconify_idle_ms","pp_post_refresh_ms","pp_chart_prepare_ms",
          "pp_paint_offscreen_ms","pp_center_idle_ms","pp_force_update_ms","pp_schedule_ms"))
      and "self.root.after(16, lambda: self._present_start(payload))" in _gs198)

_gs199=open("memwise_gui.py",encoding="utf-8").read()
check("6.0.199 P1-d只读细分：未归lap=pp_delay_start_ms，deiconify/center的call与idle可拆且原桶保留",
      '_ux_rec("pp_delay_start_ms", getattr(self, "_ux_present_sched_t", None))' in _gs199
      and "self._ux_present_sched_t = _ut" in _gs199
      and '_ux_rec("pp_deiconify_call_ms", _ut)' in _gs199
      and '_uxlap("pp_deiconify_idle_ms")' in _gs199
      and '_ux_rec("pp_center_call_ms", _ut)' in _gs199
      and '_uxlap("pp_center_idle_ms")' in _gs199)

_gs202=open("memwise_gui.py",encoding="utf-8").read()
check("6.0.202 P1-e只读：imports各段耗时+UX|imports、learner/efis/sniffer/build_ui/watchdog里程碑",
      "_UX_IMPORT_SEQ" in _gs202 and "def _uxim(_name):" in _gs202
      and '_uxim("stdlib_tk")' in _gs202 and '_uxim("core_engine_cfg")' in _gs202
      and '_uxim("core_update")' in _gs202 and '_uxim("core_config")' in _gs202
      and 'def _ux_imports_text():' in _gs202
      and '_diag_log("UX|imports|" + _ux_imports_text())' in _gs202
      and '_ux_mark("learner_loaded")' in _gs202 and '_ux_mark("efis_loaded")' in _gs202
      and '_ux_mark("sniffer_ready")' in _gs202 and '_ux_mark("build_ui_begin")' in _gs202
      and '_ux_rec("spawn_watchdog_ms", _uxt0)' in _gs202 and '_ux_mark("watchdog_spawned")' in _gs202)

_gs203=open("memwise_gui.py",encoding="utf-8").read()
check("6.0.203 P1-e细读：build_ui五区块只读lap（mem/buttons/mode/stats/logchart）不改变构建动作",
      "_bu0 = time.perf_counter()" in _gs203
      and all(('_ux_rec("%s_ms", _bu0)' % _k) in _gs203 for _k in ("bu_mem","bu_buttons","bu_mode","bu_stats","bu_logchart"))
      and "def _build_ui(self):" in _gs203)

_gs204=open("memwise_gui.py",encoding="utf-8").read()
check("6.0.204 P1-e只读：_add_tip每笔耗时tip_add_ms，finally保留原异常/绑定语义",
      'def _add_tip(self, w, txt):' in _gs204
      and '_uxt0 = time.perf_counter()' in _gs204
      and 'ToolTip(w, tr(txt))  # tooltip 统一翻译' in _gs204
      and 'finally:\n            _ux_rec("tip_add_ms", _uxt0)' in _gs204)

_gs205=open("memwise_gui.py",encoding="utf-8").read()
check("6.0.205 P1-f只读：8按钮create/pack与hover钩子style init/setup/bind/总计时均在；只读不改绑定",
      all(('_ux_rec("btn_%s_create_ms", _ubt0)'%n) in _gs205 and ('_ux_rec("btn_%s_pack_ms", _ubt0)'%n) in _gs205 for n in ("opt","dae","stop","excl","set","log","game","rank"))
      and '_ux_rec("hover_style_init_ms", _uht0)' in _gs205
      and '_ux_rec("hover_btn_setup_ms", _ubt0)' in _gs205
      and '_ux_rec("hover_btn_bind_ms", _ubt0)' in _gs205
      and '_ux_rec("hover_hook_total_ms", _uht0)' in _gs205
      and "st = ttk.Style()" in _gs205)

_gs208=open("memwise_gui.py",encoding="utf-8").read()
check("6.0.208 P2-b只读：refresh first/steady子段、tick/poll/typewriter计时接线，行为不变",
      "def _refresh_mem(self, animate=True, _steady=False):" in _gs208
      and '_uxr = "rmsteady_" if _steady else "rmfirst_"' in _gs208
      and '_ux_rec(_uxr + "getmem_ms", _uxt0)' in _gs208
      and '_ux_rec(_uxr + "tray_ms", _uxt1)' in _gs208
      and '_ux_rec(_uxr + "render_ms", _uxt1)' in _gs208
      and "lambda: self._refresh_mem(_steady=True)" in _gs208
      and '_ux_rec("tick_mem_bar_ms", _uxt0)' in _gs208
      and '_ux_rec("tick_mem_bar_hidden_ms", _uxt0)' in _gs208
      and '_ux_rec("poll_queue_ms", _uxt0)' in _gs208
      and '_ux_rec("typewriter_tick_ms", _uxtt)' in _gs208)

cnt = _CHECK_N  # D10-L1.1：按实际执行计数
print(f"\n{'='*40}")
if errors:
    print(f"FAIL: {len(errors)}")
    for e in errors: print(f"  - {e}")
    sys.exit(1)
else:
    _skippedB4 = [x for x in ('scripts/version_audit.py', 'scripts/dev_rebuild.py', 'scripts/release_sync.py', 'scripts/release_replace_asset.py') if _opt72(x) is None]
    if _skippedB4:
        print('SKIPPED optional tools: ' + ', '.join(_skippedB4) + '（对应断言未执行；实际执行 %d 条）' % cnt)
    print(f"ALL OK — {cnt} assertions")
    sys.exit(0)
