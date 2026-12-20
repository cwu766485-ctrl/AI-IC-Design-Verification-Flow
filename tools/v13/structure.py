"""Possible memory write guards only. Never prove address equality."""
def supplement(graph):
    refs=[]
    for i,e in enumerate(tuple(graph.edges)):
        sel=e.get('target_select') or {}
        if (sel.get('kind')=='element' and sel.get('index') is None
                and graph.nodes[e['target']]['kind']=='MEMORY'
                and e['kind']=='CONTROL' and e.get('assignment') is not None
                and e.get('location') and e['target']!=e['source']):
            refs.append((i,len(graph.edges)))
            graph.edges.append(dict(e,target_select=None,possible_memory_write=i))
    return refs
