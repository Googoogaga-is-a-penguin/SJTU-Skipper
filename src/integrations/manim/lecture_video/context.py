"""Select declared Markdown dependencies, without interpreting mathematical meaning."""
import re
from . import contracts
from .storage import read


def scene_context(outline, scene_md):
    parts = dict(contracts.blocks(outline, 2))
    nodes = {k:v for k,v in parts.items() if re.fullmatch(r'K\d+', k)}
    try:
        needed = {k.strip() for k in contracts.field(scene_md.split('\n### ', 1)[0], 'Knowledge').split(',')}
        pending = list(needed)
        while pending:
            key = pending.pop()
            for dependency in contracts.dependency_items(contracts.field(nodes[key], 'Dependencies')):
                if dependency not in nodes and dependency != "none" and not dependency.startswith("external: "):
                    return outline
                if dependency in nodes and dependency not in needed:
                    needed.add(dependency)
                    pending.append(dependency)
        if not needed <= nodes.keys():
            return outline
    except (contracts.ContractError, KeyError):
        return outline  # Unknown/legacy contracts retain full-context invalidation.
    # Lecture/Narrative and any global notation sections remain shared dependencies.
    # Coverage is an aggregate index; authoritative caveats live in the selected K nodes.
    selected = [(k,v) for k,v in parts.items() if k in needed or (k not in nodes and k != 'Coverage and uncertainty')]
    return '# Course Outline\n\n' + ''.join(f'## {k}\n{v}' for k,v in selected)


def equivalent_outlines(pipeline, outline, scene_md):
    """Old full-context requests are reusable only when their declared context is identical."""
    expected = scene_context(outline, scene_md)
    result = [outline]
    for path in sorted((pipeline.run/'history').glob('*/outline.md')):
        text = read(path)
        if text not in result and scene_context(text, scene_md) == expected:
            result.append(text)
    return result
