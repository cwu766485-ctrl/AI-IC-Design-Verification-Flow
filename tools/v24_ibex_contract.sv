`timescale 1ns/1ps

// Exercise the documented bus hold through a stalled request and a redirect.
// PMP and instruction errors are disabled. The bus model drops its pending response on reset.
module v24_ibex_contract;
    reg clk = 0;
    always #5 clk = ~clk;
    reg rst_n = 0, req = 0, branch = 0, grant = 0, response = 0;
    reg [31:0] branch_addr = 32'h100;
    wire instr_req, valid;
    wire [31:0] instr_addr;
    wire reset_active = !rst_n;
    wire [1:0] outstanding = dut.rdata_outstanding_q;

    ibex_prefetch_buffer dut (
        .clk_i(clk), .rst_ni(rst_n), .req_i(req),
        .branch_i(branch), .branch_spec_i(branch), .addr_i(branch_addr),
        .ready_i(1'b0), .valid_o(valid), .rdata_o(), .addr_o(),
        .err_o(), .err_plus2_o(), .instr_req_o(instr_req),
        .instr_gnt_i(grant), .instr_addr_o(instr_addr),
        .instr_rdata_i(32'h00000013), .instr_rvalid_i(response),
        .instr_err_i(1'b0), .instr_pmp_err_i(1'b0), .busy_o()
    );

    initial begin
        $dumpfile("contract.vcd");
        $dumpvars(1, v24_ibex_contract);
        repeat (2) @(negedge clk);
        rst_n = 1;
        req = 1;
        branch = 1;
        @(negedge clk);
        branch = 0;
        @(negedge clk);
        branch = 1;
        branch_addr = 32'h200;
        @(negedge clk);
        branch = 0;
        req = 0;
        grant = 1;
        @(negedge clk);
        grant = 0;
        response = 1;
        @(negedge clk);
        response = 0;
        @(negedge clk);
        req = 1;
        grant = 1;
        @(negedge clk);
        req = 0;
        grant = 0;
        rst_n = 0;
        repeat (2) @(negedge clk);
        rst_n = 1;
        repeat (2) @(negedge clk);
        $display("AICFLOW_CONTRACT_COMPLETE");
        $finish(0);
    end
endmodule
