`timescale 1ns/1ps

module axis_adapter_holdout_case #(parameter WORD_BYTES = 8) (
    input logic clk,
    output logic done = 0
);
    logic rst = 1;
    logic [WORD_BYTES*8-1:0] in_data = 0;
    logic [WORD_BYTES-1:0] in_keep = 0;
    logic in_valid = 0;
    logic in_ready;
    logic in_user = 0;
    logic [7:0] out_data;
    logic out_keep, out_valid, out_last, out_user;
    logic out_ready = 0;

    axis_adapter #(.INPUT_DATA_WIDTH(WORD_BYTES*8), .OUTPUT_DATA_WIDTH(8)) dut (
        .clk(clk), .rst(rst),
        .input_axis_tdata(in_data), .input_axis_tkeep(in_keep),
        .input_axis_tvalid(in_valid), .input_axis_tready(in_ready),
        .input_axis_tlast(1'b1), .input_axis_tuser(in_user),
        .output_axis_tdata(out_data), .output_axis_tkeep(out_keep),
        .output_axis_tvalid(out_valid), .output_axis_tready(out_ready),
        .output_axis_tlast(out_last), .output_axis_tuser(out_user)
    );

    int cycle = 0;
    int frame_length = 0;
    int observed = 0;
    int phase = 0;
    logic [WORD_BYTES*8-1:0] expected_data;
    logic expected_user;
    logic active_frame = 0;
    logic stalled = 0;
    logic [10:0] held_output;

    always @(negedge clk) begin
        cycle = cycle + 1;
        out_ready = ((cycle + phase) % 5) < 2;
    end

    always @(posedge clk) begin
        if (!rst) begin
            if (stalled && ({out_valid, out_data, out_last, out_user} !==
                            {1'b1, held_output[10:1]} || out_keep !== held_output[0]))
                $fatal(1, "output changed while stalled: width=%0d", WORD_BYTES);
            stalled = out_valid && !out_ready;
            held_output = {out_data, out_last, out_user, out_keep};
            if (out_valid && out_ready) begin
                if (!active_frame || observed >= frame_length)
                    $fatal(1, "unexpected byte: width=%0d", WORD_BYTES);
                if (out_keep !== 1'b1 || out_data !== expected_data[observed*8 +: 8] ||
                    out_last !== (observed == frame_length-1) ||
                    out_user !== (expected_user && (observed == frame_length-1)))
                    $fatal(1, "byte mismatch: width=%0d length=%0d byte=%0d", WORD_BYTES,
                           frame_length, observed);
                observed = observed + 1;
            end
        end
    end

    task automatic frame(input int length, input int offset);
        @(negedge clk);
        frame_length = length;
        observed = 0;
        active_frame = 1;
        for (int byte_index = 0; byte_index < WORD_BYTES; byte_index++)
            in_data[byte_index*8 +: 8] = 8'(18 * length + byte_index + offset);
        expected_data = in_data;
        in_keep = (1 << length) - 1;
        in_user = 1'(length);
        expected_user = in_user;
        in_valid = 1;
        do @(posedge clk); while (!in_ready);
        @(negedge clk);
        in_valid = 0;
        wait (observed == length);
        @(negedge clk);
        active_frame = 0;
        repeat (4) @(negedge clk);
    endtask

    initial begin
        repeat (3) @(posedge clk);
        @(negedge clk);
        rst = 0;
        for (int offset = 0; offset < 3; offset++) begin
            phase = offset;
            for (int length = 1; length <= WORD_BYTES; length++)
                frame(length, offset);
        end
        done = 1;
    end
endmodule

module axis_adapter_holdout;
    logic clk = 0;
    wire done_32, done_64;
    always #5 clk = ~clk;
    axis_adapter_holdout_case #(.WORD_BYTES(4)) narrow(clk, done_32);
    axis_adapter_holdout_case #(.WORD_BYTES(8)) wide(clk, done_64);
    initial begin
        wait (done_32 && done_64);
        $display("AXIS_HOLDOUT_PASS");
        $finish;
    end
    initial begin
        #10000;
        $fatal(1, "holdout timeout");
    end
endmodule
