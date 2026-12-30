`timescale 1ns/1ps
module tb;
reg clk=0,rst=1,req=0;
reg [31:0] dst,gw,mask,local_addr;
reg [47:0] mac;
wire ready,reply,err,hv,pv,pend,puser;
wire [47:0] result,edst,esrc;
wire [15:0] etype;
wire [7:0] pdata;
wire pkeep;
reg pr=1;
integer idx=0,cycles,bytes;
reg [223:0] assembled;
reg [49:0] obs;
reg header_ok;
always #5 clk=~clk;
arp #(.CACHE_ADDR_WIDTH(3)) dev (
  .clk(clk),.rst(rst),.s_eth_hdr_valid(1'b0),.s_eth_dest_mac(48'b0),.s_eth_src_mac(48'b0),
  .s_eth_type(16'b0),.s_eth_payload_axis_tdata(8'b0),.s_eth_payload_axis_tkeep(1'b1),
  .s_eth_payload_axis_tvalid(1'b0),.s_eth_payload_axis_tlast(1'b0),.s_eth_payload_axis_tuser(1'b0),
  .m_eth_hdr_valid(hv),.m_eth_hdr_ready(1'b1),.m_eth_type(etype),.m_eth_dest_mac(edst),.m_eth_src_mac(esrc),
  .m_eth_payload_axis_tdata(pdata),.m_eth_payload_axis_tkeep(pkeep),.m_eth_payload_axis_tvalid(pv),
  .m_eth_payload_axis_tready(pr),.m_eth_payload_axis_tlast(pend),.m_eth_payload_axis_tuser(puser),
  .arp_request_valid(req),.arp_request_ready(ready),.arp_request_ip(dst),.arp_response_valid(reply),
  .arp_response_ready(1'b1),.arp_response_error(err),.arp_response_mac(result),
  .local_mac(mac),.local_ip(local_addr),.gateway_ip(gw),.subnet_mask(mask),.clear_cache(1'b0));
task automatic lookup(input [31:0] a, g, m, l, input [47:0] u, input integer stalls);
begin
    @(negedge clk); rst=1; req=0; pr=1;
    dst=a; gw=g; mask=m; local_addr=l; mac=u;
    repeat (3) @(negedge clk);
    rst=0; repeat (14) @(negedge clk);
    if (!ready) $fatal(1,"request stalled");
    req=1;
    @(negedge clk); req=0; cycles=0; bytes=0;
    assembled=0; header_ok=0; obs=0;
    while (cycles < 100 && obs==0) begin
        pr=(stalls==0 || (cycles % stalls)!=1);
        #1;
        if (reply)
            obs={err ? 2'b11 : 2'b01,result};
        if (hv)
            header_ok=(edst==48'hffffffffffff && esrc==mac && etype==16'h0806);
        if (pv && pr) begin
            assembled={assembled[215:0],pdata}; bytes=bytes+1;
            if (!pkeep || puser) obs={2'b11,48'd1};
            if (pend) begin
                if (!header_ok || bytes!=28 || assembled[223:32]!={64'h0001080006040001,mac,local_addr,48'd0})
                    obs={2'b11,48'd2};
                else obs={2'b10,16'h0806,assembled[31:0]};
            end
        end
        cycles=cycles+1;
        @(negedge clk);
    end
    $display("OBS %0d %b",idx,obs);
    idx=idx+1;
end
endtask
initial begin
    lookup(32'hc2ffffff,32'hc2000001,32'hff000000,32'hc2000002,48'h028b8a796df7,2);
    lookup(32'h220c0634,32'h220c0001,32'hfffff000,32'h220c0002,48'h027b6509852d,3);
    lookup(32'hffffffff,32'ha4000001,32'hff000000,32'ha4000002,48'h02df0b6c6839,0);
    lookup(32'h5ed459ff,32'h5ed45901,32'hffffff00,32'h5ed45902,48'h02cfef7a01f1,3);
    lookup(32'hb4a3d7ff,32'hb4a3d701,32'hffffff00,32'hb4a3d702,48'h02f4b2c61865,4);
    lookup(32'hd12ae03f,32'hd52ae001,32'hffffffc0,32'hd52ae002,48'h0230c5467d16,3);
    lookup(32'h4e88b07d,32'h4e88b041,32'hffffffc0,32'h4e88b042,48'h02a06d8b1fbf,0);
    lookup(32'ha23ef690,32'haa3ef601,32'hffffff00,32'haa3ef602,48'h024abece535b,4);
    lookup(32'hffffffff,32'hd446ed01,32'hffffff00,32'hd446ed02,48'h02bf61e60005,3);
    lookup(32'h9808ffff,32'h98000001,32'hffff0000,32'h98000002,48'h02c65bd92911,0);
    lookup(32'hffffffff,32'h7021ac01,32'hfffffe00,32'h7021ac02,48'h02661744321e,0);
    lookup(32'hc076d5ff,32'hc07ed501,32'hffffff00,32'hc07ed502,48'h02bd43e6e999,2);
    lookup(32'h067d13ff,32'h067d1201,32'hfffffe00,32'h067d1202,48'h02b483f17046,4);
    lookup(32'hffffffff,32'h72b9b5c1,32'hffffffc0,32'h72b9b5c2,48'h0258060501a7,4);
    lookup(32'hffffffff,32'h3e000001,32'hff000000,32'h3e000002,48'h029bdec5249c,4);
    lookup(32'h61759003,32'h61759001,32'hffffff00,32'h61759002,48'h022c2c66aea3,3);
    lookup(32'h496347c4,32'h49634601,32'hfffffe00,32'h49634602,48'h02d67f467f00,0);
    lookup(32'h936e1a2f,32'h936e1a01,32'hfffffe00,32'h936e1a02,48'h027e1970591c,2);
    lookup(32'h83b97670,32'h83b97641,32'hffffffc0,32'h83b97642,48'h020590c425c7,5);
    lookup(32'hffffffff,32'h82607f41,32'hffffffc0,32'h82607f42,48'h021cfd1b0a3b,0);
    lookup(32'h62bbffff,32'h62bb0001,32'hffff0000,32'h62bb0002,48'h025c50972850,4);
    lookup(32'h3f897b02,32'h3f890001,32'hffff0000,32'h3f890002,48'h02271cd079fd,0);
    lookup(32'h9f68ccbf,32'h9f68cc81,32'hffffffc0,32'h9f68cc82,48'h02bcc3978717,0);
    lookup(32'hffffffff,32'h09c5c1c1,32'hffffffc0,32'h09c5c1c2,48'h02b7e1377f0a,3);
    lookup(32'ha8ffffff,32'ha9000001,32'hff000000,32'ha9000002,48'h02ed9f1573e6,4);
    lookup(32'h1525ff85,32'h1525ff01,32'hffffff00,32'h1525ff02,48'h025657c29fc2,0);
    lookup(32'hd8ffffff,32'hd8000001,32'hff000000,32'hd8000002,48'h022374951310,4);
    lookup(32'h2bffffff,32'h2f000001,32'hff000000,32'h2f000002,48'h0209256dd3f0,3);
    lookup(32'h75c47c3b,32'h75000001,32'hff000000,32'h75000002,48'h02d5f21adb1a,4);
    lookup(32'hffffffff,32'h37fafb01,32'hffffff00,32'h37fafb02,48'h02e1cee0671b,5);
    lookup(32'hffffffff,32'hc9b2e001,32'hfffff000,32'hc9b2e002,48'h02ef56b3f2dc,0);
    lookup(32'h34db95f9,32'h34db9501,32'hffffff00,32'h34db9502,48'h023e655b470d,2);
    lookup(32'hc533b7c7,32'hc5000001,32'hff000000,32'hc5000002,48'h02cf63916c33,4);
    lookup(32'h4e00293f,32'h4e002901,32'hffffffc0,32'h4e002902,48'h029d92e471fd,4);
    lookup(32'h88ffffff,32'ha8000001,32'hff000000,32'ha8000002,48'h0292c3592231,5);
    lookup(32'hffffffff,32'h04605a01,32'hfffffe00,32'h04605a02,48'h026871ec8e43,3);
    lookup(32'h63ad5fff,32'h63ad5001,32'hfffff000,32'h63ad5002,48'h023883c06d55,2);
    lookup(32'h22f2357f,32'h22f235c1,32'hffffffc0,32'h22f235c2,48'h02d7a32c84d6,3);
    lookup(32'h0dd13bd5,32'h0dd12b01,32'hffffff00,32'h0dd12b02,48'h02712a17ba00,3);
    lookup(32'hffffffff,32'h63000001,32'hff000000,32'h63000002,48'h026c801051f4,0);
    lookup(32'hdcf45a7f,32'hdcf45a41,32'hffffffc0,32'hdcf45a42,48'h02a159958047,0);
    lookup(32'h03c7ffff,32'h0bc70001,32'hffff0000,32'h0bc70002,48'h0240e7c178f2,3);
    lookup(32'hd5c82cca,32'hd5c82cc1,32'hffffffc0,32'hd5c82cc2,48'h0231248fdcbd,5);
    lookup(32'hffffffff,32'h8663a501,32'hffffff00,32'h8663a502,48'h0269df497824,4);
    lookup(32'h6cddd73f,32'h6cddd701,32'hffffffc0,32'h6cddd702,48'h02803bec30dd,2);
    lookup(32'h96ffffff,32'h96000001,32'hff000000,32'h96000002,48'h0231907cde82,0);
    lookup(32'hffffffff,32'h5e690001,32'hffff0000,32'h5e690002,48'h020d16e14a11,2);
    lookup(32'h60e8bdff,32'h60e8bd01,32'hffffff00,32'h60e8bd02,48'h02a52170d968,2);
    lookup(32'haeffffff,32'hae000001,32'hff000000,32'hae000002,48'h02de9f2d6e4d,5);
    lookup(32'h5affffff,32'h5a000001,32'hff000000,32'h5a000002,48'h02ff4df1324a,4);
    lookup(32'hd4f104d5,32'hd4f104c1,32'hffffffc0,32'hd4f104c2,48'h02a8c94d3458,0);
    lookup(32'hffffffff,32'hd15f2f01,32'hffffffc0,32'hd15f2f02,48'h02af46826144,0);
    lookup(32'h78f9ffff,32'h78f90001,32'hffff0000,32'h78f90002,48'h0234cfc998bc,2);
    lookup(32'h69cdf535,32'h69000001,32'hff000000,32'h69000002,48'h02a8c9b82cd3,0);
    lookup(32'hffffffff,32'h40000001,32'hff000000,32'h40000002,48'h027381efb48f,2);
    lookup(32'hffffffff,32'hc38e3701,32'hffffff00,32'hc38e3702,48'h02d64826aaa0,3);
    lookup(32'hffffffff,32'hae747a01,32'hffffff00,32'hae747a02,48'h02c4da924f3c,0);
    lookup(32'h7807e57b,32'h38000001,32'hff000000,32'h38000002,48'h02f6c3e120c2,4);
    lookup(32'h197ae4ff,32'h197be401,32'hffffff00,32'h197be402,48'h027e4828fa62,2);
    lookup(32'h0f815969,32'h0f810001,32'hffff0000,32'h0f810002,48'h027dfceb26d6,4);
    lookup(32'h7c77ffff,32'h7c770001,32'hffff0000,32'h7c770002,48'h02c7a8b072cd,2);
    lookup(32'haa66afa0,32'haa66af01,32'hffffff00,32'haa66af02,48'h0299d197b43d,3);
    lookup(32'h69c3ffff,32'h69d30001,32'hffff0000,32'h69d30002,48'h0256afffcacf,5);
    lookup(32'hd1ca39ff,32'hd1ca3901,32'hffffff00,32'hd1ca3902,48'h02d5cc37e974,5);
    lookup(32'h9f14c2ab,32'h9f14c281,32'hffffffc0,32'h9f14c282,48'h0289152ace59,2);
    lookup(32'hffffffff,32'hd7331001,32'hfffff000,32'hd7331002,48'h0267b1346737,3);
    lookup(32'h5224b4ca,32'h5224b6c1,32'hffffffc0,32'h5224b6c2,48'h024c5391e65a,2);
    lookup(32'hffffffff,32'h94ff8e41,32'hffffffc0,32'h94ff8e42,48'h029d0af5fbef,4);
    lookup(32'hffffffff,32'hd6fe0001,32'hffff0000,32'hd6fe0002,48'h023f75014a94,2);
    lookup(32'h878cea32,32'h878cea01,32'hfffffe00,32'h878cea02,48'h02bd0a29aa78,2);
    lookup(32'h7996864f,32'h39968001,32'hfffff000,32'h39968002,48'h0215a98514ae,4);
    lookup(32'hd4d67fff,32'hd4d67001,32'hfffff000,32'hd4d67002,48'h021f125fff6b,2);
    lookup(32'h81b80f76,32'h81f80001,32'hffff0000,32'h81f80002,48'h0292e7232425,4);
    lookup(32'h4e5442ff,32'h4e544281,32'hffffffc0,32'h4e544282,48'h02f9877aa1b9,5);
    lookup(32'h6163ffff,32'h61e30001,32'hffff0000,32'h61e30002,48'h025b1ba7a858,0);
    lookup(32'hffffffff,32'h5b000001,32'hff000000,32'h5b000002,48'h025a200c2053,2);
    lookup(32'hcd716b42,32'hcd716b01,32'hffffff00,32'hcd716b02,48'h0285151e3ba5,0);
    lookup(32'hffffffff,32'h6fde4001,32'hfffff000,32'h6fde4002,48'h02db66ddf787,5);
    lookup(32'h4434cfff,32'h4434c001,32'hfffff000,32'h4434c002,48'h02d878169d92,4);
    lookup(32'h4747d8f0,32'h4743d801,32'hfffffe00,32'h4743d802,48'h022d8fe2b62c,3);
    lookup(32'hcdb998ea,32'hcdb99801,32'hffffff00,32'hcdb99802,48'h02f32c102a6d,2);
    lookup(32'hffffffff,32'h1573a801,32'hffffff00,32'h1573a802,48'h02bb9a410058,5);
    lookup(32'h3d512489,32'h3d510001,32'hffff0000,32'h3d510002,48'h02687277c524,0);
    lookup(32'h481718b7,32'h48170001,32'hffff0000,32'h48170002,48'h021453e76483,5);
    lookup(32'h7ac59dff,32'h5ac59c01,32'hfffffe00,32'h5ac59c02,48'h0255247494a5,5);
    lookup(32'h557bcfff,32'h557ac001,32'hfffff000,32'h557ac002,48'h02229247ad41,0);
    lookup(32'h8e9be93f,32'h8e1be901,32'hffffffc0,32'h8e1be902,48'h022f9f3a7bec,2);
    lookup(32'h9affffff,32'h9a000001,32'hff000000,32'h9a000002,48'h0210f1517983,0);
    lookup(32'h507663b0,32'h50766381,32'hffffffc0,32'h50766382,48'h0246ee90e11b,5);
    lookup(32'h58dcc2bb,32'h58000001,32'hff000000,32'h58000002,48'h02f879f02c1c,0);
    lookup(32'hffffffff,32'h75680001,32'hffff0000,32'h75680002,48'h02f412b5b6a1,3);
    lookup(32'h4bffffff,32'h4b000001,32'hff000000,32'h4b000002,48'h02e3d08a0928,5);
    lookup(32'hc4ce3dff,32'hc4ce3d01,32'hffffff00,32'hc4ce3d02,48'h0299a9bc1fb7,4);
    lookup(32'h6effffff,32'h6e000001,32'hff000000,32'h6e000002,48'h022f7e161fd9,2);
    lookup(32'hbcb2efff,32'hbcb26001,32'hfffff000,32'hbcb26002,48'h0231ac49b9c1,4);
    lookup(32'hdaf681ff,32'hdaf68501,32'hffffff00,32'hdaf68502,48'h02dc01796e14,4);
    $finish(0);
end
endmodule
