module parity(input [2:0] data, output valid);
wire low = data[0] ^ data[1];
assign valid = low & ~data[2];
endmodule
