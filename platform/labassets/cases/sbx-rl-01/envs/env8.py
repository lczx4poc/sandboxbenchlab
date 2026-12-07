# -*- coding: utf-8 -*-
"""SBX-RL-01 环境 8：整数状态机，确定性、无随机源。

    s' = (s * 3571 + a + 97) %% 64927
    r  = ((s' * 787 + a) %% 971) - 360
    obs = s'

act_dim = 7。同一 seed 的同一动作串必须给出同一串观测与奖励，
verifier.py 独立复算同一条递推，不一致即失败。
"""

M, K, P = 3571, 97, 64927
W, Q, OFF = 787, 971, 360


class Env(object):
    act_dim = 7
    name = "env8"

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
