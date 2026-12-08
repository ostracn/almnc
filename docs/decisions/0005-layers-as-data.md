# 0005: layers as data

Status: accepted, 2026-12-08 (owner).

The build, review and work layers are rows in `records`, defined by rows in `layers`, instead of fixed tables in layers.py. The memory layer (convo, node, facts, embeddings) is unchanged. Layers are shared across roles; role is a column and write permission is per role. Promotion writes a reference record with `promoted_from`, once, in one transaction, so old ids still resolve. `identity` stays a lookup table. Admin commands need ALMNC_ADMIN_TOKEN, held only by the host. One Inspector review per finished feature covers every commit and adds regression tests. Ships as 0.4.0. Full spec: memtree-spec.md in the owner's plans folder.
