"""Purely synthetic teaching models generated locally without any source files."""
import math


def butane(angle):
    """Construct ideal tetrahedra about a central C–C axis at a chosen torsion."""
    cc, ch = 1.53, 1.09
    radial = math.sqrt(8)/3
    central = []
    terminal = []
    methyl = []
    methylene = []
    for side,theta in ((-1,0), (1,math.radians(angle))):
        origin = (side*cc/2, 0., 0.)
        central.append(['C', *origin])
        c, s = math.cos(theta), math.sin(theta)
        direction = (side/3, radial*c, radial*s)
        end = tuple(t+cc*v for t,v in zip(origin,direction))
        terminal.append(['C', *end])
        for delta in (-2*math.pi/3, 2*math.pi/3):
            methylene.append(['H', origin[0]+ch*side/3,
                              ch*radial*math.cos(theta+delta), ch*radial*math.sin(theta+delta)])
        # Stagger the terminal hydrogens relative to the central bond.
        along = (-side*radial, c/3, s/3)
        across = (0., -s, c)
        for phi in (math.pi, math.pi/3, -math.pi/3):
            vector = [d/3+radial*(a*math.cos(phi)+b*math.sin(phi))
                      for d,a,b in zip(direction,along,across)]
            methyl.append(['H', *(t+ch*v for t,v in zip(end,vector))])
    return [terminal[0], *central, terminal[1], *methyl, *methylene]


def _methyl_chloride(left, right, tilt):
    # A schematic chloride/methyl chloride exchange. Align the common attack
    # axis along x, then center the structures with identical atom ordering.
    atoms = [['C', 0., 0., 0.]]
    for phi in (0., 2*math.pi/3, -2*math.pi/3):
        r = math.sqrt(1.09**2-tilt**2)
        atoms.append(['H', tilt, r*math.cos(phi), r*math.sin(phi)])
    atoms.extend([['Cl', -left, 0., 0.], ['Cl', right, 0., 0.]])
    shift = sum(a[1] for a in atoms)/len(atoms)
    for a in atoms:
        a[1] -= shift
    return atoms


def sn2():
    """A schematic six-atom exchange. Neither a wavefunction nor a computed TS."""
    from wavepath import DEFINITIONS, ROLES, series
    models = [_methyl_chloride(*args) for args in
              ((3.5, 1.79, -.36), (2.35, 2.35, 0.), (1.79, 3.5, .36))]
    rmsd = [math.sqrt(sum(math.dist(a[1:],b[1:])**2 for a,b in zip(row,models[1]))/len(row))
            for row in models]
    sources = [dict(role=role, name=role+' · 教学模型', charge=-1, multiplicity=1,
                    alpha=22, beta=22) for role in ROLES]
    rows = [dict(atoms=model) for model in models]
    chosen = dict(atoms=list(range(1,7)), pairs=[[1,5],[1,6]])
    answers = [
        dict(charges=[.04,.02,.02,.02,-.95,-.15], bonds=[.02,.98]),
        dict(charges=[.10,0.,0.,0.,-.55,-.55], bonds=[.46,.46]),
        dict(charges=[.04,.02,.02,.02,-.15,-.95], bonds=[.98,.02]),
    ]
    return dict(synthetic=True, confirmed=False, selection=chosen, version='',
                definitions=dict(DEFINITIONS), sources=sources, aligned=models, references=[],
                rmsd=rmsd, orders=[list(range(1,7)) for _ in ROLES],
                series=series(rows,answers,chosen),
                warnings=['教学示例。所有结构、电荷和键级均为人为构造，未运行量化计算或波函数分析。'])
