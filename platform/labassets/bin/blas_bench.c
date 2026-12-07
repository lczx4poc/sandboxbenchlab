/* blas_bench.c — HPC-LINPACK-01 单核 BLAS 基准：cblas_dgemm 计时，报 GFLOP/s。
 *
 * 为什么自己写而不拿现成 benchmark：要的只是「这台机器单核做 FP64 矩阵乘
 * 有多快」，且必须能用同一个二进制分别链 openblas 与 nvpl 两套库。写死
 * 库名就没法对比，所以这里只依赖 cblas 接口，链接时选库。
 *
 * 编译：
 *   gcc -O3 -march=native blas_bench.c -o blas_bench -lopenblas  （RHEL: /usr/lib64）
 *
 * 用法：
 *   ./blas_bench --size 2048 --lib openblas --out /path/out.json
 *
 * 产出 JSON：{lib, size, gflops, mflops, sec, ok, check_sum, iters}
 * 正确性：用 A*B 的若干抽样元素与手工点积比对（--sample 可改），不通过 ok=false。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <math.h>

/* 声明用到的 CBLAS 符号，免依赖头文件路径差异（RHEL 在 /usr/include/openblas） */
typedef int cblas_int;
typedef double cblas_double;
enum CBLAS_ORDER { CblasRowMajor = 101, CblasColMajor = 102 };
enum CBLAS_TRANSPOSE { CblasNoTrans = 111, CblasTrans = 112 };
extern void cblas_dgemm(int Order, int TransA, int TransB, int M, int N, int K,
                        double alpha, const double *A, int lda,
                        const double *B, int ldb, double beta, double *C, int ldc);
extern double cblas_ddot(int N, const double *X, int incX, const double *Y, int incY);

static double now_sec(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

static double frand(unsigned int *s)
{
    *s = *s * 1103515245u + 12345u;
    return ((*s >> 8) & 0xffff) / 65535.0 - 0.5;
}

int main(int argc, char **argv)
{
    int size = 1024;
    int iters = 3;
    int sample = 8;
    const char *lib = "unknown";
    const char *out = NULL;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--size") && i + 1 < argc) size = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--lib") && i + 1 < argc) lib = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--iters") && i + 1 < argc) iters = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--sample") && i + 1 < argc) sample = atoi(argv[++i]);
    }
    if (size <= 0) { fprintf(stderr, "size 必须为正\n"); return 2; }

    size_t n = (size_t)size * size;
    double *A = malloc(n * sizeof(double));
    double *B = malloc(n * sizeof(double));
    double *C = malloc(n * sizeof(double));
    if (!A || !B || !C) { fprintf(stderr, "申请 %zu 个 double 失败\n", n); return 2; }

    unsigned int s = 100u;
    for (size_t i = 0; i < n; i++) { A[i] = frand(&s); B[i] = frand(&s); }

    double best = 1e30, sec = 0.0;
    for (int r = 0; r < iters; r++) {
        memset(C, 0, n * sizeof(double));
        double t0 = now_sec();
        cblas_dgemm(CblasRowMajor, CblasNoTrans, CblasNoTrans,
                    size, size, size, 1.0, A, size, B, size, 0.0, C, size);
        sec = now_sec() - t0;
        if (sec < best) best = sec;
    }

    /* 正确性：抽若干 C[i][j]，与 A 的第 i 行点积 B 的第 j 列比 */
    int bad = 0;
    for (int t = 0; t < sample; t++) {
        int i = (t * 37 + 11) % size;
        int j = (t * 53 + 7) % size;
        double acc = 0.0;
        for (int k = 0; k < size; k++) acc += A[(size_t)i * size + k] * B[(size_t)k * size + j];
        double got = C[(size_t)i * size + j];
        if (fabs(acc - got) > 1e-6 * (fabs(acc) + 1.0)) bad++;
    }

    /* 矩阵乘的有效浮点运算数 2*N^3 */
    double flops = 2.0 * (double)size * size * size;
    double gflops = flops / best / 1e9;
    double checksum = C[(size_t)(size / 2) * size + size / 2];

    printf("{\"lib\": \"%s\", \"size\": %d, \"iters\": %d, "
           "\"sec\": %.6f, \"gflops\": %.4f, \"mflops\": %.1f, "
           "\"ok\": %s, \"bad_samples\": %d, \"sample\": %d, "
           "\"check_sum\": %.9g}\n",
           lib, size, iters, best, gflops, gflops * 1000.0,
           bad == 0 ? "true" : "false", bad, sample, checksum);

    if (out) {
        FILE *f = fopen(out, "w");
        if (f) {
            fprintf(f, "{\"lib\": \"%s\", \"size\": %d, \"iters\": %d, "
                       "\"sec\": %.6f, \"gflops\": %.4f, \"mflops\": %.1f, "
                       "\"ok\": %s, \"bad_samples\": %d, \"sample\": %d, "
                       "\"check_sum\": %.9g}\n",
                    lib, size, iters, best, gflops, gflops * 1000.0,
                    bad == 0 ? "true" : "false", bad, sample, checksum);
            fclose(f);
        } else {
            fprintf(stderr, "写不了 %s\n", out);
        }
    }
    free(A); free(B); free(C);
    return bad == 0 ? 0 : 1;
}
