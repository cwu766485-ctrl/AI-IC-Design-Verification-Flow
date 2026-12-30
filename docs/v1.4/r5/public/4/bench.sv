`timescale 1ns/1ps
module tb;
reg clk=0,rst=1,launch=0,retire=0;
reg [31:0] a=0,b=0;
reg [7:0] mode=5;
wire [31:0] result;
wire ready,ovs,ovc,cys,cyc;
wire divop = mode==9 || mode==10;
wire [35:0] out={ovs,ovc,cys,cyc,(divop && b==0)?32'b0:result};
integer i=0;
always #5 clk=~clk;
mor1kx_execute_alu #(
  .FEATURE_DIVIDER("SERIAL"),.FEATURE_FPU("ENABLED"),.FEATURE_EXT("ENABLED"),
  .FEATURE_OVERFLOW("ENABLED"),.FEATURE_CARRY_FLAG("ENABLED")
) dut (
 .clk(clk), .rst(rst), .padv_decode_i(launch), .padv_execute_i(retire),
 .pipeline_flush_i(1'b0), .opc_alu_i(mode[3:0]), .opc_alu_secondary_i(4'b0),
 .imm16_i(16'b0),.immediate_i(32'b0),.immediate_sel_i(1'b0),
 .decode_immediate_i(32'b0),.decode_immediate_sel_i(1'b0),
 .decode_valid_i(launch),.decode_op_mul_i(1'b0),
 .op_alu_i(!mode[7]),.op_add_i(mode==0),.op_mul_i(1'b0),
 .op_mul_signed_i(1'b0),.op_mul_unsigned_i(1'b0),
 .op_div_i(divop),.op_div_signed_i(mode==9),.op_div_unsigned_i(mode==10),
 .op_shift_i(1'b0),.op_ffl1_i(1'b0),.op_setflag_i(1'b0),
 .op_mtspr_i(1'b0),.op_mfspr_i(1'b0),.op_movhi_i(1'b0),.op_ext_i(1'b0),
 .op_fpu_i(mode[7]?mode:8'b0),.fpu_round_mode_i(2'b0),
 .op_jbr_i(1'b0),.op_jr_i(1'b0),.immjbr_upper_i(10'b0),.pc_execute_i(32'b0),
 .adder_do_sub_i(1'b0),.adder_do_carry_i(1'b0),
 .decode_rfa_i(a),.decode_rfb_i(b),.rfa_i(a),.rfb_i(b),.flag_i(1'b0),.carry_i(1'b0),
 .carry_set_o(cys),.carry_clear_o(cyc),.overflow_set_o(ovs),.overflow_clear_o(ovc),
 .alu_result_o(result),.alu_valid_o(ready)
);
task issue(input [7:0] code, input [31:0] x, input [31:0] y);
integer k;
begin
    @(negedge clk);
    retire=0; launch=1; mode=code; a=x; b=y;
    @(negedge clk);
    launch=0; k=0; #1;
    while(ready!==1 && k<48) begin
        @(negedge clk); k=k+1;
    end
    if (ready!==1) $fatal(1,"no retirement");
    $display("OBS %0d %b",i,out);
    i=i+1; retire=1;
end
endtask
initial begin
    repeat(4) @(negedge clk); rst=0;
    issue(8'h0a,32'hee99676b,32'h00000000);
    issue(8'h84,32'hffffffff,32'h42000000);
    issue(8'h83,32'hc423c000,32'hc0800000);
    issue(8'h83,32'h441fc000,32'h40000000);
    issue(8'h0a,32'h08a287f8,32'h00000058);
    issue(8'h0a,32'h052aecd2,32'h9df3ca02);
    issue(8'h85,32'hbf800000,32'h41800000);
    issue(8'h09,32'hfdf975b8,32'h00000000);
    issue(8'h05,32'h8d04094d,32'hd91a8a23);
    issue(8'h80,32'h43500000,32'h42800000);
    issue(8'h82,32'h439c8000,32'h42800000);
    issue(8'h84,32'h00000002,32'hc0800000);
    issue(8'h00,32'hc039e2dc,32'h128b8371);
    issue(8'h81,32'h43c38000,32'h3f800000);
    issue(8'h83,32'h43fd8000,32'hc3000000);
    issue(8'h0a,32'h23252954,32'h722aaa3d);
    issue(8'h85,32'hc0000000,32'hc0000000);
    issue(8'h84,32'hfffffffd,32'h42000000);
    issue(8'h80,32'hc3828000,32'hc1000000);
    issue(8'h81,32'h43a88000,32'hc2000000);
    issue(8'h84,32'hfffffffc,32'h42800000);
    issue(8'h81,32'hc2d20000,32'hc1000000);
    issue(8'h09,32'ha25f70a9,32'h00000011);
    issue(8'h81,32'h44580000,32'h40000000);
    issue(8'h00,32'hb4b72128,32'hf6a25e03);
    issue(8'h82,32'h43ee8000,32'hc2000000);
    issue(8'h00,32'h86804c3f,32'h83761425);
    issue(8'h0a,32'hde665ebe,32'h00000000);
    issue(8'h82,32'h43da8000,32'h43000000);
    issue(8'h00,32'h797f08f0,32'hd75cac62);
    issue(8'h85,32'hc0400000,32'h40800000);
    issue(8'h82,32'h427c0000,32'hc1000000);
    issue(8'h81,32'h42c00000,32'h3f800000);
    issue(8'h82,32'hc33f0000,32'h43000000);
    issue(8'h05,32'h1e73e1bd,32'hfc8ecbfe);
    issue(8'h0a,32'h9d7a7033,32'h00000037);
    issue(8'h82,32'h43e30000,32'hc1000000);
    issue(8'h81,32'h44630000,32'h40800000);
    issue(8'h81,32'hc3710000,32'hc0800000);
    issue(8'h85,32'hc0800000,32'hc0000000);
    issue(8'h05,32'hbbb59c17,32'h2a397b6c);
    issue(8'h84,32'hfffffffb,32'hc1000000);
    issue(8'h05,32'h77d4a32c,32'hd27a57a5);
    issue(8'h82,32'hc42b0000,32'h3f800000);
    issue(8'h84,32'h00000006,32'hc0800000);
    issue(8'h83,32'h44204000,32'hc0800000);
    issue(8'h05,32'hcaed4a0f,32'hc7b13033);
    issue(8'h81,32'h44294000,32'hc3000000);
    issue(8'h83,32'h431b0000,32'hc3000000);
    issue(8'h84,32'hfffffff9,32'hc0800000);
    issue(8'h82,32'h43dc8000,32'h43000000);
    issue(8'h84,32'h00000008,32'hc2000000);
    issue(8'h84,32'h00000009,32'hc1800000);
    issue(8'h81,32'hc3868000,32'h41000000);
    issue(8'h81,32'hc3df8000,32'h40800000);
    issue(8'h84,32'hfffffff6,32'h43000000);
    issue(8'h81,32'h43790000,32'hc1800000);
    issue(8'h85,32'h40a00000,32'h43000000);
    issue(8'h09,32'hdf6e619e,32'h036c7960);
    issue(8'h83,32'h444a4000,32'h40800000);
    issue(8'h05,32'hdccdb289,32'ha314de5d);
    issue(8'h83,32'h442ec000,32'hc0000000);
    issue(8'h80,32'hc42c4000,32'hbf800000);
    issue(8'h00,32'hfdc53e87,32'hf4b33aab);
    issue(8'h00,32'hac354d8a,32'h064e1d61);
    issue(8'h09,32'h0b8afe35,32'h1a260374);
    issue(8'h80,32'hc44fc000,32'hc0800000);
    issue(8'h0a,32'hc7b7a604,32'h648b48a6);
    issue(8'h82,32'h44590000,32'h42000000);
    issue(8'h83,32'h444cc000,32'hc2800000);
    issue(8'h80,32'hc46cc000,32'h40800000);
    issue(8'h84,32'hfffffff5,32'hc0000000);
    issue(8'h85,32'h40c00000,32'h42000000);
    issue(8'h00,32'h8624cda0,32'h486fd6b8);
    issue(8'h09,32'ha0671fab,32'h00000000);
    issue(8'h05,32'h1779acb5,32'h6669a31e);
    issue(8'h82,32'hc3030000,32'hc3000000);
    issue(8'h85,32'h40e00000,32'h42000000);
    issue(8'h81,32'hc46ec000,32'h42000000);
    issue(8'h81,32'hc426c000,32'hbf800000);
    issue(8'h83,32'h442a8000,32'hc0800000);
    issue(8'h85,32'hc1000000,32'hc2800000);
    issue(8'h80,32'h44184000,32'hc2000000);
    issue(8'h0a,32'h28b32774,32'hce99e8e6);
    issue(8'h09,32'h8dcb7e22,32'h00000031);
    issue(8'h05,32'hff79a385,32'h457d351e);
    issue(8'h83,32'hc3170000,32'h41000000);
    issue(8'h05,32'h9f61298a,32'h4376d9ac);
    issue(8'h85,32'h41100000,32'h41800000);
    issue(8'h0a,32'h4fa569fa,32'h00000000);
    issue(8'h80,32'h42e00000,32'h43000000);
    issue(8'h85,32'h41200000,32'h42800000);
    issue(8'h85,32'hc1300000,32'hc0800000);
    issue(8'h0a,32'h080e22bd,32'h00000016);
    issue(8'h00,32'hbf4bcefa,32'h8581d1d0);
    issue(8'h82,32'h44710000,32'h40800000);
    issue(8'h82,32'h44448000,32'h43000000);
    issue(8'h09,32'ha640d97b,32'h0750c586);
    issue(8'h00,32'hf73d1ae2,32'h993cab81);
    issue(8'h09,32'h7a94233d,32'hb1104ecb);
    issue(8'h84,32'h0000000c,32'h41000000);
    issue(8'h85,32'h41400000,32'h42800000);
    issue(8'h84,32'h0000000d,32'h43000000);
    issue(8'h82,32'h4430c000,32'h40800000);
    issue(8'h85,32'h41500000,32'h40000000);
    issue(8'h84,32'h0000000e,32'h40000000);
    issue(8'h09,32'h28729ccc,32'h00000000);
    issue(8'h82,32'hc3fd8000,32'h40800000);
    issue(8'h80,32'hc4120000,32'hc2000000);
    issue(8'h05,32'hf4d6af1c,32'hd4fca217);
    issue(8'h00,32'h1f9734c2,32'hb13ba384);
    issue(8'h80,32'hc3838000,32'hbf800000);
    issue(8'h84,32'hfffffff1,32'hc2800000);
    issue(8'h0a,32'h3bf3fa9b,32'h68b6a7fc);
    issue(8'h00,32'h7a96b50e,32'h88a42a49);
    issue(8'h05,32'hff8a6227,32'h2f9adff9);
    issue(8'h05,32'h56c72ec3,32'h0556d34d);
    issue(8'h09,32'hbc79126f,32'h00000007);
    issue(8'h09,32'h885e5183,32'hdd394a48);
    issue(8'h05,32'h0ec4789d,32'h52cbf848);
    issue(8'h83,32'h43c38000,32'h41000000);
    issue(8'h85,32'hc1600000,32'h40800000);
    issue(8'h83,32'h44604000,32'h42800000);
    issue(8'h80,32'hc41d0000,32'hc1800000);
    issue(8'h83,32'hc1980000,32'h42800000);
    issue(8'h00,32'ha8dc7be0,32'hc2441e1f);
    issue(8'h80,32'hc459c000,32'h43000000);
    issue(8'h09,32'h3059a611,32'ha91f6503);
    issue(8'h05,32'h1fb108f3,32'h953cfea9);
    issue(8'h80,32'h440e4000,32'hc3000000);
    issue(8'h85,32'hc1700000,32'h41000000);
    issue(8'h0a,32'h80cdb990,32'hf0e3f96d);
    issue(8'h83,32'h43a88000,32'h3f800000);
    issue(8'h81,32'hc43a4000,32'hbf800000);
    issue(8'h09,32'hbbfa112d,32'h00000000);
    issue(8'h80,32'h43a00000,32'h42000000);
    issue(8'h80,32'hc36c0000,32'h41000000);
    issue(8'h0a,32'h99f21aa0,32'h00000000);
    issue(8'h0a,32'h8ea11627,32'h00000023);
    issue(8'h00,32'hc7a2dc20,32'h681a535b);
    issue(8'h84,32'hfffffff0,32'hc2000000);
    issue(8'h0a,32'hbdd17a97,32'hafa54c4e);
    issue(8'h09,32'had7433c1,32'h00000010);
    issue(8'h83,32'h41b00000,32'hc3000000);
    issue(8'h00,32'h3b55e3e2,32'hb0a3cc2c);
    issue(8'h09,32'h17f26ff9,32'h7f287556);
    issue(8'h82,32'hc3828000,32'hbf800000);
    issue(8'h05,32'ha6a4b2e6,32'had62daae);
    issue(8'h80,32'h442f8000,32'h42800000);
    issue(8'h81,32'hc40f4000,32'h40800000);
    issue(8'h09,32'hd9820824,32'h75766b1c);
    issue(8'h80,32'h444b8000,32'hc1000000);
    issue(8'h00,32'h59129c27,32'h1123cd89);
    issue(8'h81,32'h43d38000,32'h41000000);
    issue(8'h00,32'h37ed04ac,32'h506cdac2);
    issue(8'h82,32'hc4218000,32'h41000000);
    issue(8'h05,32'hf9297e56,32'ha3491ccc);
    issue(8'h83,32'hc2920000,32'h43000000);
    issue(8'h85,32'hc1800000,32'h41000000);
    issue(8'h0a,32'h37db8bc0,32'h0fcd5b76);
    $finish(0);
end
endmodule
