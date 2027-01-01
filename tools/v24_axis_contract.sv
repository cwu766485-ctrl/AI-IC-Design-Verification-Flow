`timescale 1ns/1ps

module v24_axis_contract;
    reg clk = 0, reset_active = 1;
    always #5 clk = ~clk;
    reg [31:0] input_data = 0;
    reg [3:0] input_keep = 0;
    reg input_valid = 0;
    wire input_ready;
    reg ready = 0;
    wire valid, last, keep;
    wire [7:0] data;
    wire user_out;

    axis_adapter #(.INPUT_DATA_WIDTH(32), .OUTPUT_DATA_WIDTH(8)) dut (
        .clk(clk), .rst(reset_active),
        .input_axis_tdata(input_data), .input_axis_tkeep(input_keep),
        .input_axis_tvalid(input_valid), .input_axis_tready(input_ready),
        .input_axis_tlast(1'b1), .input_axis_tuser(1'b0),
        .output_axis_tdata(data), .output_axis_tkeep(keep),
        .output_axis_tvalid(valid), .output_axis_tready(ready),
        .output_axis_tlast(last), .output_axis_tuser(user_out)
    );

    task frame(input [31:0] word, input [3:0] lanes);
        input_data = word;
        input_keep = lanes;
        input_valid = 1;
        do @(posedge clk); while (!input_ready);
        @(negedge clk);
        input_valid = 0;
        repeat (3) @(negedge clk);
        ready = 1;
        repeat (12) @(negedge clk);
        ready = 0;
    endtask

    initial begin
        $dumpfile("contract.vcd");
        $dumpvars(1, v24_axis_contract);
        repeat (3) @(negedge clk);
        reset_active = 0;
        frame(32'hc8e5d61b, 4'b0001);
        frame(32'h32a67620, 4'b0111);
        $display("AICFLOW_CONTRACT_COMPLETE");
        $finish(0);
    end

    initial begin
        #5000;
        $fatal(1, "input never accepted");
    end
endmodule
