// Synthetic public depth-three, show-ahead FIFO.
module public_fifo (
    input  logic clk, rst, push, pop,
    input  logic [7:0] din,
    output logic [7:0] dout,
    output logic full, empty
);
    localparam int DEPTH = 3;
    logic [7:0] storage [0:DEPTH-1];
    logic [1:0] write_ptr, read_ptr, used;
    wire write_en = push && (!full || pop);
    wire read_en = pop && (!empty || push);

    assign full = (used == 2'd3);
    assign empty = (used == 0);
    assign dout = empty ? din : storage[read_ptr];

    always_ff @(posedge clk) begin
        if (rst) begin
            write_ptr <= 0;
            read_ptr <= 0;
            used <= 0;
        end else begin
            if (write_en) begin
                storage[write_ptr] <= din;
                write_ptr <= write_ptr == 2'd2 ? 2'd0 : write_ptr + 2'd1;
            end
            if (read_en)
                read_ptr <= read_ptr == 2'd2 ? 2'd0 : read_ptr + 2'd1;
            case ({write_en, read_en})
                2'b10: used <= used + 2'd1;
                2'b01: used <= used - 2'd1;
                default: used <= used;
            endcase
        end
    end
endmodule
