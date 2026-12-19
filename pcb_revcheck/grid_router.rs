//! Two copper faces, 0.1 mm pitch. The host owns all fixed clearances, endpoints
//! and the independent post-route geometry check. No CAD files are read or written.
use std::{
    cmp::Reverse,
    collections::BinaryHeap,
    io::{self, Read},
};

const NONE: u16 = 0;
const BLOCK: u16 = u16::MAX;
const INF: u32 = u32::MAX;
const HOLE: usize = 8;
type Queue = BinaryHeap<Reverse<(u32, u32, u32)>>;

#[derive(Clone)]
struct Link {
    net: u16,
    a: usize,
    b: usize,
    from: u8,
    to: u8,
    priority: u32,
    path: Vec<usize>,
}

struct Grid {
    w: usize,
    size: usize,
    fixed: Vec<u16>,
    no_via: Vec<u8>, // 0 free, BLOCK closed, otherwise exclusive net
    owners: Vec<u16>,
    via_keep: Vec<u16>,
    drilled: Vec<bool>,
    centers: Vec<u16>,
    wire: Vec<u16>,
    history: Vec<u16>,
    via_history: Vec<u16>,
    dist: Vec<u32>,
    prev: Vec<u8>,
    touched: Vec<usize>,
    dirs: [isize; 8],
    around: [Vec<isize>; 3],
    heap: Queue,
}
fn disk(w: usize, radius: f64) -> Vec<isize> {
    let mut result = vec![];
    let r = radius.ceil() as isize;
    for dy in -r..=r {
        for dx in -r..=r {
            if (dx * dx + dy * dy) as f64 <= radius * radius {
                result.push(dy * (w as isize) + dx);
            }
        }
    }
    result
}
fn metric(a: usize, b: usize, w: usize) -> u32 {
    let dx = (a % w).abs_diff(b % w) as u32;
    let dy = (a / w).abs_diff(b / w) as u32;
    10 * dx.max(dy) + 4 * dx.min(dy)
}

impl Grid {
    fn new(w: usize, h: usize, fixed: Vec<u16>, no_via: Vec<u8>) -> Self {
        let size = w * h;
        let row = w as isize;
        Self {
            w,
            size,
            fixed,
            no_via,
            owners: vec![0; 2 * size],
            via_keep: vec![0; size],
            drilled: vec![false; size],
            centers: vec![0; size],
            wire: vec![0; 2 * size],
            history: vec![0; 2 * size],
            via_history: vec![0; size],
            dist: vec![INF; 2 * size],
            prev: vec![255; 2 * size],
            touched: vec![],
            dirs: [1, row + 1, row, row - 1, -1, -row - 1, -row, 1 - row],
            // Copper 0.18 mm, gap 0.18 mm, via OD 0.60 mm. Include diagonal midpoints.
            around: [disk(w, 3.75), disk(w, 5.85), disk(w, 7.90)],
            heap: Queue::new(),
        }
    }

    fn clear(&mut self) {
        self.owners.fill(NONE);
        self.via_keep.fill(NONE);
        self.drilled.fill(false);
        self.centers.fill(0);
        self.wire.fill(0);
    }
    fn paint(&mut self, id: u16, path: &[usize]) {
        for (j, &p) in path.iter().enumerate() {
            let i = p % self.size;
            let via = j > 0 && i == path[j - 1] % self.size;
            self.wire[p] = id;
            if via {
                self.centers[i] = id;
                for &delta in &self.around[2] {
                    let x = i.wrapping_add_signed(delta);
                    self.via_keep[x] = id;
                    self.drilled[x] = true;
                }
                for &delta in &self.around[1] {
                    let x = i.wrapping_add_signed(delta);
                    for at in [x, x + self.size] {
                        self.owners[at] = id;
                    }
                }
            } else {
                for &delta in &self.around[0] {
                    self.owners[p.wrapping_add_signed(delta)] = id;
                }
                for &delta in &self.around[1] {
                    self.via_keep[i.wrapping_add_signed(delta)] = id;
                }
            }
        }
    }
    // Reservation disks can overlap even between legal paths. The last
    // writer of a negotiated mask can hide an earlier owner. Recheck the
    // actual centre points, not the negotiated masks, before returning.
    fn compatible(&self, l: &Link, nets: &[u16]) -> bool {
        let mut new_holes: Vec<usize> = vec![];
        for (j, &p) in l.path.iter().enumerate() {
            let i = p % self.size;
            let via = j > 0 && i == l.path[j - 1] % self.size;
            let different = |id: u16| id != 0 && nets[id as usize] != l.net;
            if via {
                if self.no_via[i] != 0 {
                    return false;
                }
                for &off in &self.around[2] {
                    let q = i.wrapping_add_signed(off);
                    if self.centers[q] != 0 && (i != q || different(self.centers[q])) {
                        return false;
                    }
                    if new_holes.contains(&q) {
                        return false;
                    }
                }
                new_holes.push(i);
                for &off in &self.around[1] {
                    let q = i.wrapping_add_signed(off);
                    if different(self.wire[q]) || different(self.wire[q + self.size]) {
                        return false;
                    }
                }
            } else {
                if self.around[0]
                    .iter()
                    .any(|&d| different(self.wire[p.wrapping_add_signed(d)]))
                    || self.around[1]
                        .iter()
                        .any(|&d| different(self.centers[i.wrapping_add_signed(d)]))
                {
                    return false;
                }
            }
        }
        true
    }
    fn conflicts(&mut self, id: u16, path: &[usize], nets: &[u16], dirty: &mut [bool], pen: u16) {
        for (j, &p) in path.iter().enumerate() {
            let i = p % self.size;
            let via = j > 0 && i == path[j - 1] % self.size;
            let other = if via {
                self.via_keep[i]
            } else {
                self.owners[p]
            };
            if other == 0
                || (nets[other as usize] == nets[id as usize]
                    && !(via
                        && self.drilled[i]
                        && nets[self.centers[i] as usize] != nets[id as usize]))
            {
                continue;
            }
            dirty[id as usize] = true;
            dirty[other as usize] = true;
            for &delta in &self.around[0] {
                let q = p.wrapping_add_signed(delta);
                let v = i.wrapping_add_signed(delta);
                self.history[q] = self.history[q].saturating_add(pen);
                if via {
                    self.via_history[v] = self.via_history[v].saturating_add(6 * pen);
                }
            }
        }
    }
    fn find(&mut self, l: &Link, nets: &[u16], fee: u32, weight: u32, limit: usize) -> Vec<usize> {
        for p in self.touched.drain(..) {
            self.dist[p] = INF;
        }
        self.heap.clear();
        let sz = self.size;
        let start = l.a;
        let end = l.b;
        let net = l.net;
        let via_cost = if l.priority > 0 { 540 } else { 365 };
        let hard = fee == INF;
        for layer in 0..2 {
            if l.from & (1 << layer) == 0 {
                continue;
            }
            let p = start + layer * sz;
            if self.fixed[p] != 0 && self.fixed[p] != net {
                continue;
            }
            self.prev[p] = 255;
            self.dist[p] = 0;
            self.touched.push(p);
            self.heap.push(Reverse((0, 0, p as u32)));
        }
        let mut count = 0;
        while let Some(Reverse((_, cost, raw))) = self.heap.pop() {
            let p = raw as usize;
            if self.dist[p] != cost {
                continue;
            }
            let layer = p / sz;
            let here = p % sz;
            if here == end && l.to & (1 << layer) != 0 {
                let mut route = vec![p];
                let mut a = p;
                while self.prev[a] != 255 {
                    let d = self.prev[a] as usize;
                    a = if d == HOLE {
                        if a >= sz {
                            a - sz
                        } else {
                            a + sz
                        }
                    } else {
                        a.wrapping_add_signed(-self.dirs[d])
                    };
                    route.push(a);
                }
                route.reverse();
                return route;
            }
            count += 1;
            if count > limit {
                break;
            }
            let old = self.prev[p] as usize;
            for d in 0..=HOLE {
                let via = d == HOLE;
                let (q, other, extra);
                if via {
                    let reuse = nets[self.centers[here] as usize] == net;
                    if old == HOLE
                        || self.no_via[here] != 0
                        || (!reuse
                            && self.drilled[here]
                            && (hard || nets[self.via_keep[here] as usize] == net))
                    {
                        continue;
                    }
                    q = if layer == 0 { here + sz } else { here };
                    other = self.via_keep[here];
                    extra = if reuse {
                        28
                    } else {
                        via_cost + self.via_history[here] as u32
                    };
                } else {
                    q = p.wrapping_add_signed(self.dirs[d]);
                    if self.dist[q] <= cost + 3 {
                        continue;
                    }
                    let turn = if old >= 8 {
                        0
                    } else {
                        let t = old.abs_diff(d);
                        t.min(8 - t)
                    };
                    if turn >= 3 {
                        continue;
                    }
                    other = self.owners[q];
                    extra = if nets[self.wire[q] as usize] == net {
                        3 + [0, 10, 60][turn]
                    } else {
                        (if d % 2 == 0 { 10 } else { 14 }) + [0, 18, 160][turn]
                    };
                }
                if self.fixed[q] != 0 && self.fixed[q] != net {
                    continue;
                }
                let mut next = cost + extra;
                if other != 0 && nets[other as usize] != net {
                    if hard {
                        continue;
                    }
                    next += if via { fee * 9 } else { fee };
                }
                next += self.history[q] as u32;
                if next >= self.dist[q] {
                    continue;
                }
                if self.dist[q] == INF {
                    self.touched.push(q)
                }
                self.prev[q] = d as u8;
                self.dist[q] = next;
                let layer_cost = if l.to & (1 << (q / sz)) == 0 {
                    via_cost
                } else {
                    0
                };
                let estimate = metric(q % sz, end, self.w) * weight / 100 + layer_cost;
                self.heap.push(Reverse((next + estimate, next, q as u32)));
            }
        }
        vec![]
    }
}

fn solve(mut grid: Grid, links: &mut [Link], rounds: u32) {
    let n = links.len();
    let nets: Vec<_> = links.iter().map(|l| l.net).collect();
    let mut todo = vec![true; n];
    let mut best = (n, u64::MAX);
    let mut solution = vec![vec![]; n];
    let mut rng = 7777u32;
    for round in 0..rounds {
        grid.clear();
        let mut order: Vec<_> = (1..n).collect();
        let mut dirty = vec![false; n];
        let mut fail = vec![];
        let mut rank = vec![0; n];
        for i in 1..n {
            rng = rng.wrapping_mul(1664525).wrapping_add(1013904223);
            rank[i] = rng;
        }
        order.sort_by_key(|&i| {
            let l = &links[i];
            let score = if round == 0 {
                metric(l.a, l.b, grid.w)
            } else {
                rank[i]
            };
            (
                todo[i],
                if round == 0 { l.priority == 0 } else { false },
                score,
            )
        });
        let mut size = 0u64;
        for &id in &order {
            let l = &mut links[id];
            if todo[id] {
                let fee = if round + 1 == rounds {
                    INF
                } else {
                    32 + round.min(30) * 8
                };
                let mut p = if round == 0 {
                    grid.find(l, &nets, INF, 116, 175000)
                } else {
                    vec![]
                };
                if p.is_empty() {
                    p = grid.find(l, &nets, fee, 124, 3400000);
                }
                if p.is_empty() {
                    fail.push(id);
                    if fee != INF {
                        dirty[id] = true;
                    }
                }
                l.path = p;
            }
            if l.path.is_empty() {
                continue;
            }
            grid.conflicts(
                id as u16,
                &l.path,
                &nets,
                &mut dirty,
                4 + round.min(25) as u16,
            );
            grid.paint(id as u16, &l.path);
            size += l.path.len() as u64
                + 40 * l
                    .path
                    .windows(2)
                    .filter(|p| p[0].abs_diff(p[1]) == grid.size)
                    .count() as u64;
        }
        // At every iteration retain a fully collision-free subset. Unrouted
        // links remain explicit and can never pass the connectivity audit.
        let count = dirty.iter().filter(|&&b| b).count();
        let missing = (1..n)
            .filter(|&i| dirty[i] || links[i].path.is_empty())
            .count();
        eprintln!("round {round} missing {missing} conflicts {count} failed {fail:?} score {size}");
        if (missing, size) < best {
            best = (missing, size);
            for i in 1..n {
                if dirty[i] {
                    solution[i].clear()
                } else {
                    solution[i].clone_from(&links[i].path)
                }
            }
        }
        if missing == 0 || count == 0 || (round > 6 && count == fail.len()) {
            break;
        }
        todo = dirty;
    }
    grid.clear();
    for (i, p) in solution.into_iter().enumerate().skip(1) {
        links[i].path = p;
        if grid.compatible(&links[i], &nets) {
            grid.paint(i as u16, &links[i].path)
        } else {
            links[i].path.clear();
        }
    }
}
fn main() {
    // Input: dimensions, pass count, links as u32 little-endian. Two face
    // masks (u16) and a via keepout mask (u8). Leave a 10-cell border.
    let mut bytes = vec![];
    io::stdin().read_to_end(&mut bytes).unwrap();
    let mut pos = 0;
    let mut read = || {
        let v = u32::from_le_bytes(bytes[pos..pos + 4].try_into().unwrap());
        pos += 4;
        v as usize
    };
    let (w, h, rounds, n) = (read(), read(), read(), read());
    assert!(w > 20 && h > 20 && w * h < 20000000 && rounds > 0 && rounds <= 200 && n < 65534);
    let mut links = vec![Link {
        net: 0,
        a: 0,
        b: 0,
        from: 0,
        to: 0,
        priority: 0,
        path: vec![],
    }];
    for _ in 0..n {
        let (net, a, b, from, to, priority) = (read(), read(), read(), read(), read(), read());
        assert!(
            net > 0
                && net < 65535
                && a < w * h
                && b < w * h
                && (1..=3).contains(&from)
                && (1..=3).contains(&to)
        );
        links.push(Link {
            net: net as u16,
            a,
            b,
            from: from as u8,
            to: to as u8,
            priority: priority as u32,
            path: vec![],
        });
    }
    let sz = w * h;
    assert_eq!(bytes.len() - pos, sz * 5);
    let fixed: Vec<u16> = bytes[pos..pos + 4 * sz]
        .chunks_exact(2)
        .map(|b| u16::from_le_bytes([b[0], b[1]]))
        .collect();
    let avoid = bytes[pos + 4 * sz..].to_vec();
    for (p, &v) in fixed.iter().enumerate() {
        let (x, y) = (p % w, (p % sz) / w);
        if x < 10 || y < 10 || x >= w - 10 || y >= h - 10 {
            assert_eq!(v, BLOCK)
        }
    }
    solve(Grid::new(w, h, fixed, avoid), &mut links, rounds as u32);
    for (i, l) in links.iter().enumerate().skip(1) {
        print!("{}", i);
        for (j, &p) in l.path.iter().enumerate() {
            if j > 0 && j + 1 < l.path.len() && l.path[j - 1] + l.path[j + 1] == 2 * p {
                continue;
            }
            print!(" {p}");
        }
        println!();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const W: usize = 72;
    const N: usize = W * W;
    fn grid() -> Grid {
        let mut fixed = vec![BLOCK; 2 * N];
        for y in 10..W - 10 {
            for x in 10..W - 10 {
                fixed[y * W + x] = 0;
                fixed[y * W + x + N] = 0;
            }
        }
        Grid::new(W, W, fixed, vec![0; N])
    }
    fn link(net: u16) -> Link {
        Link {
            net,
            a: 30 * W + 16,
            b: 30 * W + 54,
            from: 1,
            to: 1,
            priority: 0,
            path: vec![],
        }
    }
    #[test]
    fn straight_path_and_blocked_endpoint() {
        let mut g = grid();
        let l = link(1);
        let p = g.find(&l, &[0, 1], INF, 110, 30000);
        assert_eq!(p, (l.a..=l.b).collect::<Vec<_>>());
        g.fixed[l.b] = 2;
        assert!(g.find(&l, &[0, 1], INF, 110, 30000).is_empty());
        g.fixed[l.b] = 1;
        assert!(!g.find(&l, &[0, 1], INF, 110, 30000).is_empty());
    }
    #[test]
    fn via_wall_and_keepout() {
        let mut g = grid();
        for y in 0..W {
            g.fixed[y * W + 36] = BLOCK;
        }
        let mut links = [link(0), link(1)];
        solve(g, &mut links, 6);
        assert_eq!(
            links[1]
                .path
                .windows(2)
                .filter(|s| s[0].abs_diff(s[1]) == N)
                .count(),
            2
        );
        let mut g = grid();
        for y in 0..W {
            g.fixed[y * W + 36] = BLOCK;
        }
        g.no_via.fill(1);
        solve(g, &mut links, 6);
        assert!(links[1].path.is_empty());
    }
    #[test]
    fn same_site_sharing_and_foreign_clearances() {
        let mut g = grid();
        let mut l = link(1);
        let via = 30 * W + 28;
        l.path = vec![via, via + N];
        g.paint(1, &l.path);
        let nets = [0, 1, 2];
        assert!(g.compatible(&l, &nets));
        l.net = 2;
        assert!(!g.compatible(&l, &nets));
        l.path = vec![via + 5 + N];
        assert!(!g.compatible(&l, &nets));
        l.path = vec![via + 6 + N];
        assert!(g.compatible(&l, &nets));
        l.net = 1;
        l.path = vec![via + 1, via + 1 + N];
        assert!(!g.compatible(&l, &nets));
    }
    #[test]
    fn overlaid_masks_still_detect_foreign_centre() {
        let mut g = grid();
        let mut l = link(2);
        g.paint(1, &[l.a]);
        g.paint(2, &[l.a + 5]);
        l.path = vec![l.a + 3];
        assert!(!g.compatible(&l, &[0, 1, 2]));
    }
}
