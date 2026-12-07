// tb_fir.cpp —— 8 抽头整数 FIR 的逐值验证台
//
// 与 Verilog 侧独立实现参考模型：同一串确定性激励分别喂给 RTL 与 C++ 参考
// 卷积，按输出顺序逐个比对。三条设计（直接型 / 转置型 / 饱和型）延迟不同，
// 因此不按拍对齐，而是按 out_valid 的顺序流比对——这正是接口里带
// in_ready/out_valid 的原因。
//
// 输出约定（核验器按这两个词判）：
//   成功：MATCH checked=<n> bad=0
//   失败：MISMATCH at=<n> got=<g> want=<w>
// 成功行里刻意不出现 mismatch 这个词，避免核验器把「mismatch=0」当成失败标记。
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <deque>

#include "Vfir.h"
#include "verilated.h"

static const int COEF[8] = {20, 40, 60, 56, 40, 24, 12, 4};

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);

    bool verify = false;
    int nsamp = 4000;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--verify") == 0) {
            verify = true;
            nsamp = 20000;
        }
    }

    Vfir* dut = new Vfir;
    dut->clk = 0;
    dut->rst = 1;
    dut->in_valid = 0;
    dut->in_data = 0;
    dut->eval();

    // 复位 4 拍
    for (int i = 0; i < 4; ++i) {
        dut->clk = 0; dut->eval();
        dut->clk = 1; dut->eval();
    }
    dut->rst = 0;

    std::deque<int32_t> want;
    // 8 抽头的滑窗，初值全 0 —— 与 RTL 复位后 x0..x7 全 0 一致。
    // 用 deque 只在攒满 8 个之后才开始比对是不对的：那样期望队列比 RTL 的
    // 输出晚 7 个样本，整串比下来全部错位（实测 19873/19993 全 mismatch，
    // 而设计本身没错）。
    int16_t win[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    uint64_t st = 12345;
    long checked = 0, bad = 0;
    int sent = 0;

    // 多给 nsamp + 64 拍，留出流水线排空的时间
    for (int cyc = 0; cyc < nsamp + 200; ++cyc) {
        dut->clk = 0;
        dut->eval();

        if (sent < nsamp && dut->in_ready) {
            st = st * 6364136223846793005ULL + 1442695040888963407ULL;
            int32_t v = (int32_t)((st >> 33) % 2001) - 1000;
            dut->in_data = (int16_t)v;
            dut->in_valid = 1;

            for (int k = 7; k > 0; --k) win[k] = win[k - 1];
            win[0] = (int16_t)v;
            int64_t acc = 0;
            for (int k = 0; k < 8; ++k) {
                acc += (int64_t)win[k] * COEF[k];
            }
            want.push_back((int32_t)(acc >> 8));
            ++sent;
        } else {
            dut->in_valid = 0;
        }
        // 关键：抬时钟之前先 eval 一次，把刚设的输入传进组合逻辑。
        // 少了这一次，Verilator 会在同一个 eval() 里先用上一拍的 acc 更新
        // out_data（时钟块先于组合更新执行），表现为「输出恒比输入慢一拍、
        // 且第一个样本是 0」——实测就是这样错的，不是设计算错。
        dut->eval();

        dut->clk = 1;
        dut->eval();

        if (dut->out_valid) {
            int32_t got = (int32_t)dut->out_data;
            if (!want.empty()) {
                int32_t w = want.front();
                want.pop_front();
                ++checked;
                if (got != w) {
                    if (bad < 5) {
                        std::printf("MISMATCH at=%ld got=%d want=%d\n", checked, got, w);
                    }
                    ++bad;
                }
            }
        }
    }

    if (bad == 0 && checked >= nsamp) {
        std::printf("MATCH checked=%ld bad=0 (taps=8 shift=8)\n", checked);
    } else {
        std::printf("MISMATCH total bad=%ld checked=%ld expect=%d\n", bad, checked, nsamp);
    }

    dut->final();
    delete dut;
    return bad == 0 ? 0 : 1;
}
