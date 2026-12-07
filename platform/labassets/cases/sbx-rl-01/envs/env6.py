# -*- coding: utf-8 -*-
"""SBX-RL-01 环境 6：整数状态机，确定性、无随机源。

    s' = (s * 1301 + a + 53) %% 64951
    r  = ((s' * 577 + a) %% 983) - 300
    obs = s'

act_dim = 8。同一 seed 的同一动作串必须给出同一串观测与奖励，
verifier.py 独立复算同一条递推，不一致即失败。
"""

M, K, P = 1301, 53, 64951
W, Q, OFF = 577, 983, 300


class Env(object):
    act_dim = 8
    name = "env6"

    def reset(self, seed=0):
        self.s = seed % P
        return self.s

    def step(self, a):
        a = int(a) % self.act_dim
        self.s = (self.s * M + a + K) % P
        r = ((self.s * W + a) % Q) - OFF
        return self.s, r

    def rollout(self, actions):
        obs, rew = [], []
        for a in actions:
            o, r = self.step(a)
            obs.append(o)
            rew.append(r)
        return obs, rew
