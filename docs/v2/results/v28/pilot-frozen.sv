module roadmap_fifo(
    input logic clk, rst, push, pop, input logic [7:0] din,
    output logic [7:0] dout, output logic full, empty
);
    localparam integer DEPTH = 3;
    logic [7:0] storage[0:DEPTH-1];
    logic [1:0] wp, rp, count;
    wire take_push = push && (!full || pop);
    wire take_pop = pop && (!empty || push);
    assign empty = count == 0;
    assign full = count == DEPTH;
    assign dout = empty ? din : storage[rp];
    always_ff @(posedge clk) begin
        if (rst) begin
            wp <= 0;
            rp <= 0;
            count <= 0;
        end else begin
            if (take_push) begin
                storage[wp] <= din;
                wp <= wp == DEPTH-1 ? 0 : wp + 1'b1;
            end
            if (take_pop) rp <= rp == DEPTH-1 ? 0 : rp + 1'b1;
            case ({take_push,take_pop})
                2'b10: count <= count + 1'b1;
                2'b01: count <= count - 1'b1;
                default: count <= count;
            endcase
        end
    end
endmodule
