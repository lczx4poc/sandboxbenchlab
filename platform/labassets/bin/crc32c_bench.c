/* crc32c_bench.c — CRC32C 吞吐基准（验证档用，可直接在真机复跑）
 *
 * 为什么不是 Python：CRC32C 的价值就在「算得快」，用解释器逐字节算出来的
 * 数只反映解释器，不反映 CPU 的 CRC 指令。这里编译成原生程序，SSE4.2
 * 可用时走硬件指令，否则退回查表实现，并在输出里写明用的是哪条路径。
 *
 * 用法：crc32c_bench --file <path> [--threads 1] --out <json>
 * 输出：{"file":...,"bytes":...,"mode":"sse4.2|table","mb_s":...,"seconds":...}
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>

static uint32_t table[256];

static void build_table(void) {
    const uint32_t poly = 0x82F63B78u; /* CRC-32C 反射多项式 */
    for (uint32_t i = 0; i < 256; i++) {
        uint32_t c = i;
        for (int k = 0; k < 8; k++)
            c = (c & 1) ? (poly ^ (c >> 1)) : (c >> 1);
        table[i] = c;
    }
}

static uint32_t crc_table(const uint8_t *p, size_t n) {
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++)
        c = table[(c ^ p[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

#ifdef __SSE4_2__
#include <nmmintrin.h>
static uint32_t crc_hw(const uint8_t *p, size_t n) {
    uint64_t c = 0xFFFFFFFFFFFFFFFFull;
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        uint64_t v;
        memcpy(&v, p + i, 8);
        c = _mm_crc32_u64(c, v);
    }
    uint32_t c32 = (uint32_t)c;
    for (; i < n; i++)
        c32 = _mm_crc32_u8(c32, p[i]);
    return c32 ^ 0xFFFFFFFFu;
}
#endif

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

int main(int argc, char **argv) {
    const char *file = NULL, *out = NULL;
    int threads = 1, repeat = 3;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--file") && i + 1 < argc) file = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--threads") && i + 1 < argc) threads = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--repeat") && i + 1 < argc) repeat = atoi(argv[++i]);
    }
    if (!file) { fprintf(stderr, "用法: crc32c_bench --file <path> [--out x.json]\n"); return 2; }
    if (repeat < 1) repeat = 1;

    FILE *f = fopen(file, "rb");
    if (!f) { fprintf(stderr, "打不开 %s\n", file); return 2; }
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return 2; }
    long sz = ftell(f);
    rewind(f);
    if (sz <= 0) { fprintf(stderr, "%s 是空文件\n", file); fclose(f); return 2; }
    uint8_t *buf = (uint8_t *)malloc((size_t)sz);
    if (!buf) { fprintf(stderr, "内存不足\n"); fclose(f); return 2; }
    size_t got = fread(buf, 1, (size_t)sz, f);
    fclose(f);
    if (got != (size_t)sz) { fprintf(stderr, "读取不完整\n"); free(buf); return 2; }

    build_table();
    const char *mode = "table";
    uint32_t sum = 0;
    double t0 = now_s();
    for (int r = 0; r < repeat; r++) {
#ifdef __SSE4_2__
        sum = crc_hw(buf, got);
        mode = "sse4.2";
#else
        sum = crc_table(buf, got);
#endif
    }
    double dt = (now_s() - t0) / repeat;
    double mb = (double)got / (1024.0 * 1024.0);

    printf("crc32c %s bytes=%zu crc=0x%08x %.1f MB/s (mode=%s)\n",
           file, got, sum, mb / dt, mode);
    if (out) {
        FILE *o = fopen(out, "w");
        if (o) {
            fprintf(o, "{\"file\":\"%s\",\"bytes\":%zu,\"crc32c\":\"0x%08x\","
                       "\"mode\":\"%s\",\"threads\":%d,\"repeat\":%d,"
                       "\"seconds\":%.4f,\"mb_s\":%.1f}\n",
                    file, got, sum, mode, threads, repeat, dt, mb / dt);
            fclose(o);
        }
    }
    free(buf);
    return 0;
}
