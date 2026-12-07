// tb_top.cpp —— top.v 的仿真驱动：跑固定拍数、回一个校验和
//
// 用例第 4 步给的是 `/tmp/top-01 +cycles=1000000 +seed=$i`，所以拍数与种子
// 都从 plusargs 取；不传时用默认值，保证手工单独跑也能出结果。
// 校验和放在输出里，是为了「同一种子两次跑结果一致」这件事可以被外部核对，
// 而不是只看它有没有崩。
#include <cstdio>
#include <cstdint>
#include <cstring>

#include "Vtop.h"
#include "verilated.h"

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);

    long cycles = 200000;
    uint64_t seed = 1;
    for (int i = 1; i < argc; ++i) {
        long v = 0;
        unsigned long long s = 0;
        if (std::sscanf(argv[i], "+cycles=%ld", &v) == 1 && v > 0) cycles = v;
        if (std::sscanf(argv[i], "+seed=%llu", &s) == 1 && s > 0) seed = s;
    }

    Vtop* dut = new Vtop;
    dut->clk = 0;
    dut->rst = 1;
    dut->in_valid = 0;
    dut->in_data = 0;
    dut->eval();
    for (int i = 0; i < 4; ++i) {
        dut->clk = 0; dut->eval();
        dut->clk = 1; dut->eval();
    }
    dut->rst = 0;

    uint64_t st = seed * 6364136223846793005ULL + 1442695040888963407ULL;
    uint64_t sum = 0;
    long got = 0;

    for (long c = 0; c < cycles; ++c) {
        dut->clk = 0;
        dut->eval();

        st = st * 6364136223846793005ULL + 1442695040888963407ULL;
        int32_t v = (int32_t)((st >> 33) % 2001) - 1000;
        dut->in_data = (int16_t)v;
        dut->in_valid = 1;
        // 抬时钟前先 eval：见 tb_fir.cpp 里的同一处说明
        dut->eval();

        dut->clk = 1;
        dut->eval();

        if (dut->out_valid) {
            sum = sum * 1000003ULL + (uint64_t)(uint32_t)dut->out_sum;
            ++got;
        }
    }

    std::printf("cycles=%ld seed=%llu outs=%ld checksum=%016llx\n",
                cycles, (unsigned long long)seed, got,
                (unsigned long long)(sum & 0xffffffffffffffffULL));

    dut->final();
    delete dut;
    return 0;
}
