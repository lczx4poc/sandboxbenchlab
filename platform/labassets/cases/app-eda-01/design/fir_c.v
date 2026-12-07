// fir_c.v —— 同一 8 抽头 FIR 的宽累加 + 饱和实现（2 拍输出延迟）
//
// 与前两份的差别：中间累积用 48 位，移位后按 32 位有符号做饱和截断。
// 本用例的激励幅度（|x| ≤ 1000、系数和 256）下不会触发饱和，因此
// 饱和分支只是把「溢出怎么办」写进设计，不改变逐值比对的结果。
module fir (
    input  wire                clk,
    input  wire                rst,
    input  wire                in_valid,
    input  wire signed [15:0]  in_data,
    output wire                in_ready,
    output reg                 out_valid,
    output reg  signed [31:0]  out_data
);
    localparam signed [15:0] C0 = 20, C1 = 40, C2 = 60, C3 = 56,
                             C4 = 40, C5 = 24, C6 = 12, C7 = 4;

    reg signed [15:0] x0, x1, x2, x3, x4, x5, x6, x7;
    reg signed [47:0] shreg;
    reg               v1;

    wire signed [31:0] p0 = in_data * C0;
    wire signed [31:0] p1 = x0 * C1;
    wire signed [31:0] p2 = x1 * C2;
    wire signed [31:0] p3 = x2 * C3;
    wire signed [31:0] p4 = x3 * C4;
    wire signed [31:0] p5 = x4 * C5;
    wire signed [31:0] p6 = x5 * C6;
    wire signed [31:0] p7 = x6 * C7;

    // 32 位乘积显式扩到 48 位再累加：混着写会报 WIDTHEXPAND 并中止编译
    wire signed [47:0] e0 = {{16{p0[31]}}, p0};
    wire signed [47:0] e1 = {{16{p1[31]}}, p1};
    wire signed [47:0] e2 = {{16{p2[31]}}, p2};
    wire signed [47:0] e3 = {{16{p3[31]}}, p3};
    wire signed [47:0] e4 = {{16{p4[31]}}, p4};
    wire signed [47:0] e5 = {{16{p5[31]}}, p5};
    wire signed [47:0] e6 = {{16{p6[31]}}, p6};
    wire signed [47:0] e7 = {{16{p7[31]}}, p7};

    wire signed [47:0] acc = e0 + e1 + e2 + e3 + e4 + e5 + e6 + e7;
    wire signed [47:0] sh  = acc >>> 8;

    assign in_ready = 1'b1;

    always @(posedge clk) begin
        if (rst) begin
            x0 <= 16'sd0; x1 <= 16'sd0; x2 <= 16'sd0; x3 <= 16'sd0;
            x4 <= 16'sd0; x5 <= 16'sd0; x6 <= 16'sd0; x7 <= 16'sd0;
            shreg <= 48'sd0; v1 <= 1'b0;
            out_valid <= 1'b0; out_data <= 32'sd0;
        end else begin
            x0 <= in_data;
            x1 <= x0; x2 <= x1; x3 <= x2; x4 <= x3;
            x5 <= x4; x6 <= x5; x7 <= x6;
            shreg <= sh;
            v1 <= in_valid;
            out_valid <= v1;
            if (v1) begin
                if (shreg > 48'sd2147483647)
                    out_data <= 32'sd2147483647;
                else if (shreg < -48'sd2147483648)
                    out_data <= -32'sd2147483648;
                else
                    out_data <= shreg[31:0];
            end
        end
    end
endmodule
