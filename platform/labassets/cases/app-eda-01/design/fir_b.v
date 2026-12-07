// fir_b.v —— 同一个 8 抽头 FIR 的转置型两级流水实现（2 拍输出延迟）
//
// 与 fir_a 的区别只在结构：转置型把「抽头累加」摊到寄存器里，路径更短；
// 数学上是同一个卷积，整数结果必须与 fir_a 逐值相等。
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

    // 转置结构的中间累加器：40 位足够容纳 8 个 16 位乘积的部分和
    reg signed [39:0] z1, z2, z3, z4, z5, z6, z7;
    reg signed [39:0] stage1;
    reg               v1;

    // 乘积按 32 位算完再显式扩到 40 位：直接用 40 位的被乘数去乘，
    // 56 位的结果会触发 WIDTHTRUNC 告警并中止编译。
    // 注意：注释别以 "verilator" 开头——工具链会把它当成元注释指令，
    // 报 "Unknown verilator comment" 直接拒绝编译。
    wire signed [31:0] q0 = in_data * C0;
    wire signed [31:0] q1 = in_data * C1;
    wire signed [31:0] q2 = in_data * C2;
    wire signed [31:0] q3 = in_data * C3;
    wire signed [31:0] q4 = in_data * C4;
    wire signed [31:0] q5 = in_data * C5;
    wire signed [31:0] q6 = in_data * C6;
    wire signed [31:0] q7 = in_data * C7;

    wire signed [39:0] s0 = {{8{q0[31]}}, q0};
    wire signed [39:0] s1 = {{8{q1[31]}}, q1};
    wire signed [39:0] s2 = {{8{q2[31]}}, q2};
    wire signed [39:0] s3 = {{8{q3[31]}}, q3};
    wire signed [39:0] s4 = {{8{q4[31]}}, q4};
    wire signed [39:0] s5 = {{8{q5[31]}}, q5};
    wire signed [39:0] s6 = {{8{q6[31]}}, q6};
    wire signed [39:0] s7 = {{8{q7[31]}}, q7};

    assign in_ready = 1'b1;

    always @(posedge clk) begin
        if (rst) begin
            z1 <= 40'sd0; z2 <= 40'sd0; z3 <= 40'sd0; z4 <= 40'sd0;
            z5 <= 40'sd0; z6 <= 40'sd0; z7 <= 40'sd0;
            stage1 <= 40'sd0; v1 <= 1'b0;
            out_valid <= 1'b0; out_data <= 32'sd0;
        end else begin
            // 第一级：抽头寄存器链（转置型）
            z7 <= s7;
            z6 <= s6 + z7;
            z5 <= s5 + z6;
            z4 <= s4 + z5;
            z3 <= s3 + z4;
            z2 <= s2 + z3;
            z1 <= s1 + z2;
            stage1 <= s0 + z1;

            // 第二级：定点移位并寄存输出
            // 延迟必须与 out_valid 一致：stage1(t+1) 存的是 x[t] 的卷积和，
            // v1(t+1) 存的是 in_valid(t)，两者同拍打出去 → 输出延迟 2 拍。
            v1 <= in_valid;
            out_valid <= v1;
            if (v1) begin
                out_data <= stage1[39:8];
            end
        end
    end
endmodule
