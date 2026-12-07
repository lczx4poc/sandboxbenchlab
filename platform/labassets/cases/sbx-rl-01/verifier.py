# -*- coding: utf-8 -*-
"""SBX-RL-01 独立验证器：按各自的递推复算同一串动作下的观测与奖励。

与 envs/env*.py 是两份独立代码：这边把参数与递推写死在一张表里，
不 import 环境模块。两边算出来不一致，说明环境实现（或环境指纹）变了，
资格就不该通过——这正是「160 组输出逐值核对」要挡住的事。

动作序列的生成规则必须与 rlbench._scripted_actions 完全一致，
否则比的是两串不同的动作，核对没有意义。
"""
from __future__ import annotations

MASK64 = (1 << 64) - 1
MUL = 6364136223846793005
INC = 1442695040888963407

# name -> 参数；与 envs/env*.py 逐项对应，改了一边必须同时改另一边，
# 否则资格立刻失败——这正是这条用例要的「指纹变了就报警」。
_TABLE = {
    "env1": dict(M=1103, K=17, P=65521, W=97, Q=1000, OFF=400, A=4),
    "env2": dict(M=2411, K=29, P=65519, W=131, Q=997, OFF=350, A=3),
    "env3": dict(M=3907, K=7, P=65003, W=211, Q=1013, OFF=500, A=5),
    "env4": dict(M=521, K=101, P=64997, W=307, Q=991, OFF=380, A=6),
    "env5": dict(M=7919, K=13, P=64969, W=419, Q=1009, OFF=450, A=4),
    "env6": dict(M=1301, K=53, P=64951, W=577, Q=983, OFF=300, A=8),
    "env7": dict(M=6151, K=1, P=64937, W=691, Q=977, OFF=420, A=3),
    "env8": dict(M=3571, K=97, P=64927, W=787, Q=971, OFF=360, A=7),
}


def actions_for(seed, horizon, act_dim):
    """与 rlbench 的整数 LCG 一字不差。"""
    x = (seed * MUL + INC) & MASK64
    out = []
    for _ in range(horizon):
        x = (x * MUL + INC) & MASK64
        out.append((x >> 33) % act_dim)
    return out


def rollout(name, seed, actions, horizon, act_dim):
    p = _TABLE[name]
    M, K, P, W, Q, OFF = p["M"], p["K"], p["P"], p["W"], p["Q"], p["OFF"]
    s = seed % P
    obs, rew = [], []
    for a in actions:
        a = int(a) % p["A"]
        s = (s * M + a + K) % P
        rew.append(((s * W + a) % Q) - OFF)
        obs.append(s)
    return obs, rew
