// top.v —— 8 通道 FIR 阵列 + 求和树
//
// 存在的理由：单条 8 抽头 FIR 让 Verilator 生成的 C++ 太小（编译两秒就完），
// 测不出「构建耗时」这件事。这里把通道数放大到 8 路，让 RTL 展开后的 C++
// 规模足以反映工具链的编译负担。
//
// 写法说明：这里刻意不用「线网数组 + generate」——那是 SystemVerilog 的写法，
// 用 .v 扩展名交给 Verilator 时按 Verilog-2001 解析会报错。改成子模块参数化
// 实例化，Verilator 4/5 与 iverilog 都能吃。
module chan_fir #(
    // 位宽必须显式写 16 位：写成 parameter integer OFF 时 OFF 是 32 位，
    // 下面 C0 = 20 + OFF 会按 32 位做加法，Verilator 报 WIDTH 告警并中止。
    parameter signed [15:0] OFF = 0
) (
    input  wire                clk,
    input  wire                rst,
    input  wire                in_valid,
    input  wire signed [15:0]  in_data,
    output reg  signed [31:0]  out_data,
    output reg                 out_valid
);
    // 每通道第一个系数错开 OFF，其余不变；系数和仍为 256，定点位移不变
    localparam signed [15:0] C0 = 16'sd20 + OFF;
    localparam signed [15:0] C1 = 40, C2 = 60, C3 = 56,
                             C4 = 40, C5 = 24, C6 = 12, C7 = 4;

    reg signed [15:0] x0, x1, x2, x3, x4, x5, x6, x7;

    wire signed [31:0] p0 = in_data * C0;
    wire signed [31:0] p1 = x0 * C1;
    wire signed [31:0] p2 = x1 * C2;
    wire signed [31:0] p3 = x2 * C3;
    wire signed [31:0] p4 = x3 * C4;
    wire signed [31:0] p5 = x4 * C5;
    wire signed [31:0] p6 = x5 * C6;
    wire signed [31:0] p7 = x6 * C7;

    wire signed [63:0] e0 = {{32{p0[31]}}, p0};
    wire signed [63:0] e1 = {{32{p1[31]}}, p1};
    wire signed [63:0] e2 = {{32{p2[31]}}, p2};
    wire signed [63:0] e3 = {{32{p3[31]}}, p3};
    wire signed [63:0] e4 = {{32{p4[31]}}, p4};
    wire signed [63:0] e5 = {{32{p5[31]}}, p5};
    wire signed [63:0] e6 = {{32{p6[31]}}, p6};
    wire signed [63:0] e7 = {{32{p7[31]}}, p7};

    wire signed [63:0] acc = e0 + e1 + e2 + e3 + e4 + e5 + e6 + e7;

    always @(posedge clk) begin
        if (rst) begin
            x0 <= 16'sd0; x1 <= 16'sd0; x2 <= 16'sd0; x3 <= 16'sd0;
            x4 <= 16'sd0; x5 <= 16'sd0; x6 <= 16'sd0; x7 <= 16'sd0;
            out_valid <= 1'b0; out_data <= 32'sd0;
        end else begin
            x0 <= in_data;
            x1 <= x0; x2 <= x1; x3 <= x2; x4 <= x3;
            x5 <= x4; x6 <= x5; x7 <= x6;
            out_valid <= in_valid;
            if (in_valid) begin
                out_data <= acc[39:8];
            end
        end
    end
endmodule


module top (
    input  wire                clk,
    input  wire                rst,
    input  wire                in_valid,
    input  wire signed [15:0]  in_data,
    output wire                out_valid,
    output wire signed [31:0]  out_sum
);
    wire signed [31:0] y0, y1, y2, y3, y4, y5, y6, y7;
    wire v0, v1, v2, v3, v4, v5, v6, v7;

    chan_fir #(.OFF(0)) u0 (clk, rst, in_valid, in_data, y0, v0);
    chan_fir #(.OFF(1)) u1 (clk, rst, in_valid, in_data, y1, v1);
    chan_fir #(.OFF(2)) u2 (clk, rst, in_valid, in_data, y2, v2);
    chan_fir #(.OFF(3)) u3 (clk, rst, in_valid, in_data, y3, v3);
    chan_fir #(.OFF(4)) u4 (clk, rst, in_valid, in_data, y4, v4);
    chan_fir #(.OFF(5)) u5 (clk, rst, in_valid, in_data, y5, v5);
    chan_fir #(.OFF(6)) u6 (clk, rst, in_valid, in_data, y6, v6);
    chan_fir #(.OFF(7)) u7 (clk, rst, in_valid, in_data, y7, v7);

    // 先逐项符号扩展到 64 位再加，不要直接写 y0 + y1 + ... ：
    // 8 个 32 位相加的结果仍是 32 位，赋给 64 位 LHS 时 Verilator 报
    // 「ADD expects 64 bits on the LHS, but LHS's VARREF 'y0' generates 32 bits」。
    wire signed [63:0] z0 = {{32{y0[31]}}, y0};
    wire signed [63:0] z1 = {{32{y1[31]}}, y1};
    wire signed [63:0] z2 = {{32{y2[31]}}, y2};
    wire signed [63:0] z3 = {{32{y3[31]}}, y3};
    wire signed [63:0] z4 = {{32{y4[31]}}, y4};
    wire signed [63:0] z5 = {{32{y5[31]}}, y5};
    wire signed [63:0] z6 = {{32{y6[31]}}, y6};
    wire signed [63:0] z7 = {{32{y7[31]}}, y7};

    wire signed [63:0] total = z0 + z1 + z2 + z3 + z4 + z5 + z6 + z7;

    reg signed [63:0] sum_r;
    reg               va;          // 各通道 out_valid 相同（同构、同拍），取一路延时即可
    reg               vb;

    always @(posedge clk) begin
        if (rst) begin
            sum_r <= 64'sd0; va <= 1'b0; vb <= 1'b0;
        end else begin
            sum_r <= total;
            va <= v0;
            vb <= va;
        end
    end

    assign out_valid = vb;
    assign out_sum   = sum_r[31:0];
endmodule
