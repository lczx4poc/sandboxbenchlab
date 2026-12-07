// fir_a.v —— 8 抽头整数 FIR，直接型实现（1 拍输出延迟）
//
// 三份设计（a/b/c）对外接口完全一致，只有内部结构不同：a 是直接型，
// b 是转置型两级流水，c 是宽累加 + 饱和。系数相同、定点位移相同，
// 因此同一串激励下三者输出必须逐值相等——这正是用例第 2 步要核的事。
module fir (
    input  wire                clk,
    input  wire                rst,
    input  wire                in_valid,
    input  wire signed [15:0]  in_data,
    output wire                in_ready,
    output reg                 out_valid,
    output reg  signed [31:0]  out_data
);
    // 系数之和 = 256，右移 8 位即为 1.0 增益
    localparam signed [15:0] C0 = 20, C1 = 40, C2 = 60, C3 = 56,
                             C4 = 40, C5 = 24, C6 = 12, C7 = 4;

    reg signed [15:0] x0, x1, x2, x3, x4, x5, x6, x7;

    // 每个乘积先落到 32 位，再显式符号扩展到 64 位参与累加。
    // 直接写 `p0 + p1 + ...` 会让 Verilator 报 WIDTHEXPAND（32 位加法进 64 位
    // LHS），而它把告警当错误直接中止——不是「能不能跑」的问题，是根本编不过。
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

    assign in_ready = 1'b1;

    always @(posedge clk) begin
        if (rst) begin
            x0 <= 16'sd0; x1 <= 16'sd0; x2 <= 16'sd0; x3 <= 16'sd0;
            x4 <= 16'sd0; x5 <= 16'sd0; x6 <= 16'sd0; x7 <= 16'sd0;
            out_valid <= 1'b0;
            out_data  <= 32'sd0;
        end else begin
            x0 <= in_data;
            x1 <= x0; x2 <= x1; x3 <= x2; x4 <= x3;
            x5 <= x4; x6 <= x5; x7 <= x6;
            out_valid <= in_valid;
            if (in_valid) begin
                // acc >>> 8 是 64 位，直接赋给 32 位会报 WIDTHTRUNC；
                // 取 [39:8] 等价且位宽正好，符号位也带对了。
                out_data <= acc[39:8];
            end
        end
    end
endmodule
