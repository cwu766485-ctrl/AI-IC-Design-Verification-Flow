"""Fail closed on checker forms outside the two synchronous protocols."""
import re
from pyslang import syntax


def bind(debug, *, alpha=False):
    f=debug.failure
    path='source/monitor.sv'
    if (debug.wave is not None or path not in debug.challenge['inputs'] or
            f.get('source')!='monitor.sv' or f.get('tag')!='TIMEOUT' or f.get('message')!='WAIT_EXPIRED'):
        return None,{}
    text=debug.store.public_path(path).read_text()
    if any(x in text for x in ('`','//','/*')):
        return None,{}
    tree=syntax.SyntaxTree.fromText(text)
    if len(tree.diagnostics) or tree.root.kind.name!='ModuleDeclaration':
        return None,{}
    instances=[m for m in tree.root.members if m.kind.name=='HierarchyInstantiation']
    top=debug.config['compile']['top']
    if len(instances)!=1 or instances[0].type.valueText!=top or len(instances[0].instances)!=1:
        return None,{}
    inst=instances[0].instances[0]
    # In the opt-in arm, bind local variables by declaration slots and
    # validate their actual usage against the complete clocked protocol below.
    aliases = {}
    if alpha:
        ident = r'([A-Za-z_]\w*)'
        header = re.match(
            rf'\s*module\s+{ident}\s*;\s*reg\s+{ident}\s*=\s*0\s*,\s*{ident}\s*=\s*1\s*,'
            rf'\s*{ident}\s*=\s*0\s*;\s*wire\s+{ident}\s*,\s*{ident}\s*;\s*integer\s+{ident}\s*=\s*0\s*;', text)
        if not header or len(set(header.groups())) != 7:
            return None, {}
        aliases = dict(zip(header.groups(), ('tb','clk','rst','req','busy','aux','count')))
    pins={}
    for c in inst.connections:
        if c.kind.name=='Comma':
            continue
        m=re.fullmatch(r'\.(\w+)\((\w+)\)',re.sub(r'\s+','',str(c)))
        if not m or (alpha and m[2] not in aliases) or aliases.get(m[2], m[2]) in pins:
            return None,{}
        pins[aliases.get(m[2], m[2])]=top+'.'+m[1]
    if set(pins)!={'clk','rst','req','busy','aux'} or len(set(pins.values()))!=5:
        return None,{}
    for signal,name in pins.items():
        node=debug.graph.nodes.get(name,{})
        if node.get('width')!=1 or node.get('direction')!=('Out' if signal in ('busy','aux') else 'In'):
            return None,{}
    errors=[]
    def visit(node):
        if isinstance(node,syntax.SyntaxNode) and node.kind.name=='InvocationExpression' and str(node.left).strip()=='$error':
            errors.append(tree.sourceManager.getLineNumber(node.sourceRange.start))
    tree.root.visit(visit)
    if errors!=[f.get('line')]:
        return None,{}
    # Verify the entire sampling schedule and reject any extra writer, reset or cancel.
    def normalize(s):
        return re.sub(r'"[^"]*"|[A-Za-z_]\w*', lambda m: aliases.get(
            m[0], '<undeclared>' if m[0] in aliases.values() else m[0]), s)
    compact=lambda s:re.sub(r'\s+','',s)
    prefix=compact('module tb; reg clk=0,rst=1,req=0; wire busy,aux; integer count=0;')
    prefix+=compact(normalize(str(instances[0])))+compact("""
    always #5 clk=~clk;
    initial begin
    repeat(2) @(negedge clk);
    rst=0; req=1; @(negedge clk); req=0;
    if(busy!==1'b1) $fatal(1);
    """)
    suffix=compact("""if(busy===1'b1) begin
    $error("WAIT_EXPIRED"); $finish; end
    if(busy!==1'b0) $fatal(1);
    $display("EXIT"); $finish; end endmodule""")
    for mode,body in [('loop',"while(count<40 && busy===1'b1) begin @(negedge clk); count=count+1; end"),
                      ('deadline',"repeat(40) @(negedge clk);")]:
        if compact(normalize(text))==prefix+compact(body)+suffix:
            return (pins['busy'],pins['req'],debug.store.add_span(path,1,errors[0])),dict(protocol=mode)
    return None,{}
