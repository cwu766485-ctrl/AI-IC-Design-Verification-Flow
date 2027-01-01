`timescale 1ns/1ps

module release_case #(parameter LANES = 2) (input logic clk, output logic done = 0);
    logic rst = 1, iv = 0, il = 0, iu = 0, ir, ov, ol, ou, ok, ready = 0;
    logic [LANES*8-1:0] id = 0;
    logic [LANES-1:0] ik = 0;
    logic [7:0] od;

    axis_adapter #(.INPUT_DATA_WIDTH(LANES*8), .OUTPUT_DATA_WIDTH(8)) dut (
        .clk(clk), .rst(rst),
        .input_axis_tdata(id), .input_axis_tkeep(ik), .input_axis_tvalid(iv),
        .input_axis_tready(ir), .input_axis_tlast(il), .input_axis_tuser(iu),
        .output_axis_tdata(od), .output_axis_tkeep(ok), .output_axis_tvalid(ov),
        .output_axis_tready(ready), .output_axis_tlast(ol), .output_axis_tuser(ou)
    );

    localparam PACKETS = 2 * LANES;
    int rx_packet = 0, rx_byte = 0;
    logic [7:0] lfsr = 8'h95 ^ LANES;
    logic stalled = 0;
    logic [10:0] held;

    function automatic int tail_bytes(input int packet);
        return 1 + (packet % LANES);
    endfunction

    function automatic logic [7:0] data_byte(input int packet, input int index);
        return 8'(151 + 23 * packet + 7 * index);
    endfunction

    always @(negedge clk) begin
        lfsr = {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
        ready = lfsr[0] && lfsr[1];
    end

    always @(posedge clk) begin
        if (!rst) begin
            if (stalled && ({od, ok, ol, ou} !== held || ov !== 1'b1))
                $fatal(1, "stall mismatch: lanes=%0d", LANES);
            stalled = ov && !ready;
            held = {od, ok, ol, ou};
            if (ov && ready) begin
                if (rx_packet >= PACKETS || ok !== 1'b1 ||
                    od !== data_byte(rx_packet, rx_byte) ||
                    ol !== (rx_byte == LANES + tail_bytes(rx_packet) - 1) ||
                    ou !== (ol && (rx_packet % 2 != 0)))
                    $fatal(1, "byte mismatch: lanes=%0d packet=%0d index=%0d", LANES,
                           rx_packet, rx_byte);
                if (ol) begin
                    rx_packet = rx_packet + 1;
                    rx_byte = 0;
                end else begin
                    rx_byte = rx_byte + 1;
                end
            end
        end
    end

    task automatic send(input int packet, input logic terminal);
        @(negedge clk);
        for (int lane = 0; lane < LANES; lane++)
            id[lane*8 +: 8] = data_byte(packet, lane + (terminal ? LANES : 0));
        ik = terminal ? LANES'((1 << tail_bytes(packet)) - 1) : '1;
        il = terminal;
        iu = terminal && (packet % 2 != 0);
        iv = 1;
        do @(posedge clk); while (!ir);
    endtask

    initial begin
        repeat (3) @(posedge clk);
        @(negedge clk);
        rst = 0;
        for (int packet = 0; packet < PACKETS; packet++) begin
            send(packet, 0);
            send(packet, 1);
        end
        @(negedge clk);
        iv = 0;
        wait (rx_packet == PACKETS);
        repeat (32) @(negedge clk);
        done = 1;
    end
endmodule

module axis_adapter_release_holdout;
    logic clk = 0;
    wire done_16, done_128;
    always #5 clk = ~clk;
    release_case #(.LANES(2)) narrow(clk, done_16);
    release_case #(.LANES(16)) wide(clk, done_128);
    initial begin
        wait (done_16 && done_128);
        $display("AXIS_HOLDOUT_PASS");
        $finish;
    end
    initial begin
        #150000;
        $fatal(1, "holdout timeout");
    end
endmodule
