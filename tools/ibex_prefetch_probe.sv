`timescale 1ns/1ps

// Public stimulus derived from the PR 907 problem statement.
module tb;
    reg clk = 0;
    always #5 clk = ~clk;
    reg rst_n = 0, req = 0, branch = 0, ready = 0, grant = 0, response = 0;
    reg [31:0] data = 0;
    wire valid, instr_req;
    wire [31:0] addr, instr_addr, instruction;
    wire [2:0] request_observation = {valid && addr == 32'h100, instr_req,
                                       instr_addr == 32'h108};
    wire [2:0] data_observation = {valid, addr == 32'h106, instruction == 32'h12340093};
    integer index = 0;

    ibex_prefetch_buffer dut (
        .clk_i(clk), .rst_ni(rst_n), .req_i(req),
        .branch_i(branch), .branch_spec_i(branch), .addr_i(32'h100),
        .ready_i(ready), .valid_o(valid), .rdata_o(instruction), .addr_o(addr),
        .err_o(), .err_plus2_o(),
        .instr_req_o(instr_req), .instr_gnt_i(grant), .instr_addr_o(instr_addr),
        .instr_rdata_i(data), .instr_rvalid_i(response),
        .instr_err_i(1'b0), .instr_pmp_err_i(1'b0), .busy_o()
    );

    task step;
        @(posedge clk);
        @(negedge clk);
    endtask

    initial begin
        step();
        rst_n = 1;
        branch = 1;
        req = 1;
        grant = 1;
        step();
        branch = 0;
        step();
        req = 0;
        grant = 0;
        response = 1;
        data = 32'h00000013; // Complete aligned instruction.
        step();
        data = 32'h00930001; // C.NOP followed by the low half of an instruction.
        step();
        response = 0;
        // Both fetched words remain queued. Allow a request for the missing third word.
        req = 1;
        #1;
        `ifdef AICFLOW_MEASURE
        $display("OBS %0d %b", index, request_observation);
        `else
        $display("AICFLOW_PROBE valid=%0d head=0x%08x instr_req=%0d next=0x%08x",
                 valid, addr, instr_req, instr_addr);
        if (request_observation !== 3'b111)
            $fatal(1, "AICFLOW_PROBE_FAIL");
        `endif
        grant = 1;
        ready = 1;
        step();
        grant = 0;
        req = 0;
        response = 1;
        data = 32'hcafe1234;
        step();
        index = 1;
        `ifdef AICFLOW_MEASURE
        $display("OBS %0d %b", index, data_observation);
        `else
        $display("AICFLOW_ASSEMBLY valid=%0d addr=0x%08x instruction=0x%08x",
                 valid, addr, instruction);
        if (data_observation !== 3'b111)
            $fatal(1, "AICFLOW_PROBE_FAIL");
        $display("AICFLOW_PROBE_PASS");
        `endif
        $finish(0);
    end
endmodule
