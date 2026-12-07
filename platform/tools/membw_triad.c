/* membw_triad.c — STREAM 口径的内存带宽基准（自实现，不依赖官方源码）
 *
 * 为什么不用 sysbench memory：它顺序读同一块缓冲区，预取 + L3 命中会把
 * 数字抬到远超 DRAM 物理带宽（16 核实测过 383 GiB/s，物理上不可能）。
 *
 * 这里按 STREAM 的四个 kernel（copy/scale/add/triad）实现，工作集由调用方
 * 指定，脚本按 LLC 推算，保证 3 个数组之和远超最后一级缓存。
 *
 * 输出（stdout）：
 *   VAL <triad MiB/s>      供 sb_bench.sh 的 bench 驱动聚合
 *   copy/scale/add/triad 四行明细，便于人工核对
 * 诊断（stderr）：工作集大小、校验值，防止编译器把循环优化掉。
 *
 * 编译：gcc -O3 -fopenmp -o membw_triad membw_triad.c
 * 用法：./membw_triad [元素数] [重复轮数] [线程数]
 */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#ifdef _OPENMP
#include <omp.h>
#endif

#define MIB (1024.0 * 1024.0)

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

/* 把结果写回数组，避免 -O3 把整段循环判成死代码删掉 */
static double g_sink;

int main(int argc, char **argv)
{
    long n = 64000000;          /* 64M × 8B × 3 = 1.46 GiB，压过任何 LLC */
    int reps = 5;
    int threads = 0;            /* 0 = OpenMP 默认（全部可用核） */
    if (argc > 1) n = atol(argv[1]);
    if (argc > 2) reps = atoi(argv[2]);
    if (argc > 3) threads = atoi(argv[3]);
    if (n < 1024) n = 1024;
    if (reps < 1) reps = 1;
#ifdef _OPENMP
    if (threads > 0) omp_set_num_threads(threads);
#else
    threads = 1;
#endif

    double *a = (double *)malloc((size_t)n * sizeof(double));
    double *b = (double *)malloc((size_t)n * sizeof(double));
    double *c = (double *)malloc((size_t)n * sizeof(double));
    if (!a || !b || !c) {
        fprintf(stderr, "malloc failed for %ld elements\n", n);
        return 1;
    }
    for (long i = 0; i < n; i++) {
        a[i] = 1.0;
        b[i] = 2.0;
        c[i] = 0.0;
    }
    const double scalar = 3.0;

    double best[4] = {0, 0, 0, 0};   /* copy, scale, add, triad */
    for (int r = 0; r < reps; r++) {
        double t0 = now_s();
#pragma omp parallel for schedule(static)
        for (long i = 0; i < n; i++) c[i] = a[i];
        double t1 = now_s();
#pragma omp parallel for schedule(static)
        for (long i = 0; i < n; i++) b[i] = scalar * c[i];
        double t2 = now_s();
#pragma omp parallel for schedule(static)
        for (long i = 0; i < n; i++) c[i] = a[i] + b[i];
        double t3 = now_s();
#pragma omp parallel for schedule(static)
        for (long i = 0; i < n; i++) a[i] = b[i] + scalar * c[i];
        double t4 = now_s();

        /* 字节数按 STREAM 的定义：copy/scale 读写各一次，add/triad 读二写一 */
        double v[4];
        v[0] = (2.0 * (double)n * 8.0) / (t1 - t0) / MIB;
        v[1] = (2.0 * (double)n * 8.0) / (t2 - t1) / MIB;
        v[2] = (3.0 * (double)n * 8.0) / (t3 - t2) / MIB;
        v[3] = (3.0 * (double)n * 8.0) / (t4 - t3) / MIB;
        for (int k = 0; k < 4; k++)
            if (v[k] > best[k]) best[k] = v[k];
    }

    g_sink = a[n - 1] + b[n - 2] + c[n - 3];
    fprintf(stderr, "elements=%ld working_set=%.1f MiB reps=%d threads=%d sink=%.3f\n",
            n, 3.0 * (double)n * 8.0 / MIB, reps, threads, g_sink);

    printf("VAL %.1f\n", best[3]);
    printf("copy  %.1f\n", best[0]);
    printf("scale %.1f\n", best[1]);
    printf("add   %.1f\n", best[2]);
    printf("triad %.1f\n", best[3]);

    free(a);
    free(b);
    free(c);
    return 0;
}
