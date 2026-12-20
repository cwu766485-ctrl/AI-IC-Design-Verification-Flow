// Synthetic single-port, two-word memory. MUT is set only by the evaluator.
module memory(input wire clk, rst, rd, wr, cancel, addr, input wire [7:0] data,
              output reg valid, output reg [7:0] payload);
  localparam integer M = `MUT;
  reg [7:0] words[0:1];
  reg pending;
  reg [7:0] delayed;
  wire read_enable = rd && !cancel;
  wire write_enable = wr && (!cancel || M == 8);
  always @(posedge clk) begin
    if (rst) begin
      valid <= 0;
      pending <= 0;
      delayed <= 0;
      payload <= 0;
      if (M != 7 || valid === 1'bx) begin
        words[0] <= 0;
        words[1] <= 0;
      end
    end else begin
      if (write_enable && M != 1) words[addr] <= data;
      pending <= read_enable;
      delayed <= words[addr];
      if (M == 3) begin
        valid <= pending;
        payload <= delayed;
      end else begin
        valid <= (M == 9) ? 1'bx : (read_enable || (M == 4 && valid));
        if (read_enable)
          payload <= words[(M == 2) ? 0 : addr] ^
                     ((M == 5) ? 8'h01 : ((M == 6) ? 8'h80 : 8'h00));
      end
    end
  end
endmodule
