"""Offline Aegis commands."""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from .provenance import canonical_json


def register_aegis(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for name in ("aegis-arena", "aegis-record-attempt", "aegis-immune"):
        arena = sub.add_parser(name)
        for field in ("plan", "tape", "out"):
            arena.add_argument("--"+field, type=Path, required=True)
        for field in ("plan-sha256", "tape-sha256", "as-of"):
            arena.add_argument("--"+field, required=True)
        if name == "aegis-arena":
            modes = arena.add_mutually_exclusive_group()
            modes.add_argument("--shared-features", action="store_true")
            modes.add_argument("--adaptive-features", action="store_true")
        if name == "aegis-record-attempt":
            arena.add_argument("--previous-sha256", required=True)
    register = sub.add_parser("aegis-verify-registration")
    for field in ("plan", "trust", "approval", "out"):
        register.add_argument("--"+field, type=Path, required=True)
    for field in ("plan-sha256", "trust-sha256", "approval-sha256", "as-of"):
        register.add_argument("--"+field, required=True)
    axiom = sub.add_parser("aegis-axiom")
    for field in ("graph", "out"):
        axiom.add_argument("--"+field, type=Path, required=True)
    for field in ("graph-sha256", "as-of"):
        axiom.add_argument("--"+field, required=True)
    axiom.add_argument("--before")
    for name in ("aegis-court", "aegis-hydra", "aegis-parallax"):
        court = sub.add_parser(name)
        for field in ("input", "out"):
            court.add_argument("--"+field, type=Path, required=True)
        for field in ("input-sha256", "as-of"):
            court.add_argument("--"+field, required=True)
    for name in ("aegis-omega", "aegis-ghost"):
        omega = sub.add_parser(name)
        for field in ("input", "graph", "out"):
            omega.add_argument("--"+field, type=Path, required=True)
        for field in ("input-sha256", "graph-sha256", "as-of"):
            omega.add_argument("--"+field, required=True)
    for name in ("aegis-mirage", "aegis-foundry", "aegis-institutional-lab", "aegis-nemesis"):
        rehearsal = sub.add_parser(name)
        rehearsal.add_argument("--out", type=Path, required=True)
    for name in ("aegis-review-cycle", "aegis-verify-cycle-custody", "aegis-firewall"):
        cycle = sub.add_parser(name)
        for field in ("graph", "court", "hydra", "ghost", "omega"):
            cycle.add_argument("--"+field, type=Path, required=True)
            cycle.add_argument("--"+field+"-sha256", required=True)
        cycle.add_argument("--out", type=Path, required=True)
        cycle.add_argument("--as-of", required=True)
        if name == "aegis-firewall":
            cycle.add_argument("--policy", type=Path, required=True)
            cycle.add_argument("--policy-sha256", required=True)
        if name == "aegis-verify-cycle-custody":
            for field in ("trust", "receipt"):
                cycle.add_argument("--"+field, type=Path, required=True)
                cycle.add_argument("--"+field+"-sha256", required=True)
            cycle.add_argument("--expected-parent", required=True)
            cycle.add_argument("--expected-sequence", type=int, required=True)
            cycle.add_argument("--verify-at", required=True)
    darwin = sub.add_parser("aegis-darwin")
    for field in ("court", "hydra"):
        darwin.add_argument("--"+field, type=Path, required=True)
        darwin.add_argument("--"+field+"-sha256", required=True)
    darwin.add_argument("--as-of", required=True)
    darwin.add_argument("--out", type=Path, required=True)
    singularity = sub.add_parser("aegis-singularity")
    for field in ("policy", "court", "measurements"):
        singularity.add_argument("--"+field, type=Path, required=True)
        singularity.add_argument("--"+field+"-sha256", required=True)
    singularity.add_argument("--as-of", required=True)
    singularity.add_argument("--out", type=Path, required=True)
    for name in ("aegis-compression-lab", "aegis-compression-atlas", "aegis-dispatch-lab"):
        compression = sub.add_parser(name)
        compression.add_argument("--samples", type=int, default=100)
        compression.add_argument("--out", type=Path, required=True)
    for name in ("aegis-ablation-plan", "aegis-resource-frontier", "aegis-marginal-resource"):
        ablation = sub.add_parser(name)
        ablation.add_argument("--input", type=Path, required=True)
        ablation.add_argument("--input-sha256", required=True)
        ablation.add_argument("--out", type=Path, required=True)
    factorial = sub.add_parser("aegis-factorial")
    for field in ("plan", "observations"):
        factorial.add_argument("--"+field, type=Path, required=True)
        factorial.add_argument("--"+field+"-sha256", required=True)
    factorial.add_argument("--out", type=Path, required=True)
    measurement = sub.add_parser("aegis-verify-measurement")
    for field in ("benchmark", "trust", "receipt"):
        measurement.add_argument("--"+field, type=Path, required=True)
        measurement.add_argument("--"+field+"-sha256", required=True)
    measurement.add_argument("--sequence", type=int, required=True)
    measurement.add_argument("--previous", required=True)
    measurement.add_argument("--verify-at", required=True)
    measurement.add_argument("--out", type=Path, required=True)
    debt = sub.add_parser("aegis-complexity-review")
    debt.add_argument("--input", type=Path, required=True)
    debt.add_argument("--input-sha256", required=True)
    debt.add_argument("--maximum-extra-peak-bytes", type=int, required=True)
    debt.add_argument("--minimum-cpu-saving", type=float, required=True)
    debt.add_argument("--out", type=Path, required=True)
    capsule = sub.add_parser("aegis-capsules")
    for field in ("plan", "evidence", "trust"):
        capsule.add_argument("--"+field, type=Path, required=True)
        capsule.add_argument("--"+field+"-sha256", required=True)
    capsule.add_argument("--as-of", required=True)
    capsule.add_argument("--out", type=Path, required=True)
    unified = sub.add_parser("aegis-unified-qualification")
    for field in ("manifest", "registry", "inputs", "out"):
        unified.add_argument("--"+field, type=Path, required=True)
    for field in ("manifest-sha256", "expected-chain", "as-of"):
        unified.add_argument("--"+field, required=True)
    screen = sub.add_parser("aegis-arena-screen")
    screen.add_argument("--candidates", type=int, default=10000)
    screen.add_argument("--out", type=Path, required=True)
    hyperion = sub.add_parser("aegis-hyperion")
    hyperion.add_argument("--core-samples", type=int, default=5000)
    hyperion.add_argument("--durable-samples", type=int, default=128)
    hyperion.add_argument("--candidates", type=int, default=2000)
    hyperion.add_argument("--out", type=Path, required=True)
    for name in ("aegis-archive-audit", "aegis-historical-screen"):
        historical = sub.add_parser(name)
        historical.add_argument("--archive", type=Path, required=True)
        historical.add_argument("--archive-sha256", required=True)
        historical.add_argument("--out", type=Path, required=True)
        if name == "aegis-historical-screen":
            for field in ("symbol", "start", "end"):
                historical.add_argument("--"+field, required=True)
            historical.add_argument("--assumed-spread-bps", type=float, required=True)
            historical.add_argument("--candidates", type=int, default=10000)
    corpus = sub.add_parser("aegis-corpus-audit")
    corpus.add_argument("--source", nargs=2, action="append", required=True,
                        metavar=("ARCHIVE", "SHA256"))
    corpus.add_argument("--out", type=Path, required=True)
    search = sub.add_parser("aegis-search-attempts")
    search.add_argument("--receipts", type=Path, nargs="+", required=True)
    search.add_argument("--head", required=True)
    search.add_argument("--query", default="")


def run_aegis(args: argparse.Namespace) -> int | None:
    if args.command not in {
        "aegis-arena", "aegis-record-attempt", "aegis-search-attempts", "aegis-immune",
        "aegis-verify-registration", "aegis-mirage", "aegis-axiom", "aegis-court", "aegis-hydra",
        "aegis-parallax", "aegis-omega", "aegis-foundry", "aegis-ghost", "aegis-review-cycle",
        "aegis-verify-cycle-custody", "aegis-darwin", "aegis-firewall", "aegis-singularity",
        "aegis-compression-lab", "aegis-compression-atlas", "aegis-ablation-plan",
        "aegis-resource-frontier", "aegis-dispatch-lab", "aegis-factorial",
        "aegis-marginal-resource", "aegis-verify-measurement", "aegis-complexity-review",
        "aegis-capsules", "aegis-institutional-lab", "aegis-nemesis",
        "aegis-unified-qualification", "aegis-arena-screen", "aegis-hyperion",
        "aegis-archive-audit", "aegis-historical-screen", "aegis-corpus-audit",
    }:
        return None
    from .aegis_arena import run_arena
    from .paper_artifact_io import publish_private_artifact

    try:
        if args.command == "aegis-corpus-audit":
            from .aegis_history import audit_corpus

            corpus_report = audit_corpus(tuple((Path(p), h) for p, h in args.source))
            publish_private_artifact(args.out, canonical_json(corpus_report).encode())
            print(canonical_json({"report_sha256": corpus_report.report_sha256,
                                  "call_rows": corpus_report.call_rows,
                                  "repeated": corpus_report.repeated_exact_call_records,
                                  "holdout_eligible": False}))
            return 0
        if args.command == "aegis-archive-audit":
            from .aegis_history import audit_archive

            audit = audit_archive(args.archive, args.archive_sha256)
            publish_private_artifact(args.out, canonical_json(audit).encode())
            print(canonical_json({"report_sha256": audit.report_sha256,
                                  "members": len(audit.members),
                                  "call_rows": sum(c.rows for c in audit.calls),
                                  "holdout_eligible": audit.holdout_eligible}))
            return 0
        if args.command == "aegis-historical-screen":
            from datetime import date

            from .aegis_history import historical_screen

            result = historical_screen(
                args.archive, args.archive_sha256, args.symbol,
                date.fromisoformat(args.start), date.fromisoformat(args.end),
                assumed_spread_bps=args.assumed_spread_bps, candidates=args.candidates,
            )
            publish_private_artifact(args.out, canonical_json(result).encode())
            print(canonical_json({"report_sha256": result.report_sha256,
                                  "complete_sessions": result.complete_sessions,
                                  "status": result.screening.status,
                                  "blockers": result.blockers}))
            return 0 if result.screening.status == "ABSTAIN" else 1
        if args.command == "aegis-hyperion":
            from .aegis_hyperion import run_hyperion

            contention = run_hyperion(args.core_samples, args.durable_samples, args.candidates)
            publish_private_artifact(args.out, canonical_json(contention).encode())
            print(canonical_json({
                "baseline_core": contention.baseline_core, "loaded_core": contention.loaded_core,
                "baseline_durable": contention.baseline_durable,
                "loaded_durable": contention.loaded_durable,
                "behavioral_agreement": contention.behavioral_agreement,
                "blockers": contention.blockers,
            }))
            return 0 if contention.behavioral_agreement else 1
        if args.command == "aegis-arena-screen":
            from .aegis_screen import benchmark_screen

            screening = benchmark_screen(args.candidates)
            raw = canonical_json(screening)
            publish_private_artifact(args.out, raw.encode())
            print(canonical_json({
                "slots": screening.slots, "cpu_ns": screening.cpu_ns, "wall_ns": screening.wall_ns,
                "slots_per_second": screening.slots_per_second,
                "reference_agreement": screening.reference_agreement,
                "distinct_behaviors": screening.screen.distinct_behaviors,
                "shortlist": screening.screen.shortlist, "status": screening.screen.status,
                "report_sha256": screening.report_sha256,
            }))
            return 0 if screening.reference_agreement else 1
        if args.command == "aegis-unified-qualification":
            from .aegis_unified import review_unified

            raw = canonical_json(review_unified(
                args.manifest, args.manifest_sha256, registry=args.registry, inputs=args.inputs,
                expected_chain=args.expected_chain, as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 1
        if args.command == "aegis-nemesis":
            from .aegis_nemesis import run_nemesis

            nemesis = run_nemesis()
            raw = canonical_json(nemesis)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0 if nemesis.passed else 1
        if args.command == "aegis-institutional-lab":
            from .aegis_institutional import run_institutional_lab

            lab = run_institutional_lab()
            raw = canonical_json(lab)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0 if lab.passed else 1
        if args.command == "aegis-capsules":
            from .aegis_capsule import review_capsules

            raw = canonical_json(review_capsules(
                args.plan, args.plan_sha256, args.evidence, args.evidence_sha256,
                args.trust, args.trust_sha256, as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-verify-measurement":
            from .aegis_measurement import verify_measurement

            raw = canonical_json(verify_measurement(
                args.benchmark, args.benchmark_sha256, args.trust, args.trust_sha256,
                args.receipt, args.receipt_sha256, sequence=args.sequence,
                previous=args.previous, verify_at=datetime.fromisoformat(args.verify_at),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-complexity-review":
            from .aegis_marginal import review_marginal
            from .aegis_measurement import assess_complexity

            raw = canonical_json(assess_complexity(
                review_marginal(args.input, args.input_sha256),
                maximum_extra_peak_bytes=args.maximum_extra_peak_bytes,
                minimum_cpu_saving=args.minimum_cpu_saving,
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-marginal-resource":
            from .aegis_marginal import review_marginal

            raw = canonical_json(review_marginal(args.input, args.input_sha256))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-factorial":
            from .aegis_factorial import evaluate_factorial

            raw = canonical_json(evaluate_factorial(
                args.plan, args.plan_sha256, args.observations, args.observations_sha256,
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-dispatch-lab":
            from .aegis_dispatch_lab import run_dispatch_lab

            dispatch_report = run_dispatch_lab(args.samples)
            raw = canonical_json(dispatch_report)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0 if dispatch_report.all_equal else 1
        if args.command == "aegis-resource-frontier":
            from .aegis_resource_frontier import review_frontier

            raw = canonical_json(review_frontier(args.input, args.input_sha256))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-ablation-plan":
            from .aegis_ablation import plan_ablations

            raw = canonical_json(plan_ablations(args.input, args.input_sha256))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-compression-atlas":
            from .aegis_compression_atlas import run_atlas

            atlas = run_atlas(args.samples)
            raw = canonical_json(atlas)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0 if atlas.all_equal else 1
        if args.command == "aegis-compression-lab":
            from .aegis_compression_lab import run_compression_lab

            benchmark = run_compression_lab(args.samples)
            raw = canonical_json(benchmark)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0 if benchmark.all_equal else 1
        if args.command == "aegis-singularity":
            from .aegis_singularity import review_singularity

            raw = canonical_json(review_singularity(
                policy=args.policy, policy_pin=args.policy_sha256,
                court=args.court, court_pin=args.court_sha256,
                measurements=args.measurements, measurements_pin=args.measurements_sha256,
                as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 1
        if args.command == "aegis-firewall":
            from .aegis_cycle import Source
            from .aegis_firewall import review_firewall

            firewall = review_firewall(
                policy=args.policy, policy_pin=args.policy_sha256,
                graph=Source(args.graph, args.graph_sha256),
                court=Source(args.court, args.court_sha256),
                hydra=Source(args.hydra, args.hydra_sha256),
                ghost=Source(args.ghost, args.ghost_sha256),
                omega=Source(args.omega, args.omega_sha256),
                as_of=datetime.fromisoformat(args.as_of),
            )
            raw = canonical_json(firewall)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 1
        if args.command == "aegis-darwin":
            from .aegis_darwin import assess_agents

            raw = canonical_json(assess_agents(
                args.court, args.court_sha256, args.hydra, args.hydra_sha256,
                as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-verify-cycle-custody":
            from .aegis_custody import verify_cycle_custody
            from .aegis_cycle import Source

            custody = verify_cycle_custody(
                graph=Source(args.graph, args.graph_sha256),
                court=Source(args.court, args.court_sha256),
                hydra=Source(args.hydra, args.hydra_sha256),
                ghost=Source(args.ghost, args.ghost_sha256),
                omega=Source(args.omega, args.omega_sha256),
                trust=Source(args.trust, args.trust_sha256),
                receipt=Source(args.receipt, args.receipt_sha256),
                expected_parent=args.expected_parent, expected_sequence=args.expected_sequence,
                as_of=datetime.fromisoformat(args.as_of),
                verify_at=datetime.fromisoformat(args.verify_at),
            )
            raw = canonical_json(custody)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-review-cycle":
            from .aegis_cycle import Source, review_cycle

            cycle = review_cycle(
                graph=Source(args.graph, args.graph_sha256),
                court=Source(args.court, args.court_sha256),
                hydra=Source(args.hydra, args.hydra_sha256),
                ghost=Source(args.ghost, args.ghost_sha256),
                omega=Source(args.omega, args.omega_sha256),
                as_of=datetime.fromisoformat(args.as_of),
            )
            raw = canonical_json(cycle)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 1 if cycle.status == "REHEARSAL_FAILED" else 0
        if args.command == "aegis-ghost":
            from .aegis_ghost import assess_continuity

            raw = canonical_json(assess_continuity(
                args.input, args.input_sha256, args.graph, args.graph_sha256,
                as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-foundry":
            from .aegis_foundry import run_foundry

            foundry = run_foundry()
            raw = canonical_json(foundry)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0 if foundry.passed else 1
        if args.command == "aegis-omega":
            from .aegis_omega import load_omega

            raw = canonical_json(load_omega(
                args.input, args.input_sha256, args.graph, args.graph_sha256,
                as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-parallax":
            from .aegis_parallax import load_parallax

            raw = canonical_json(load_parallax(
                args.input, args.input_sha256, as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-hydra":
            from .aegis_hydra import load_hydra

            raw = canonical_json(load_hydra(
                args.input, args.input_sha256, as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-court":
            from .aegis_court import load_court

            raw = canonical_json(load_court(
                args.input, args.input_sha256, as_of=datetime.fromisoformat(args.as_of),
            ))
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-axiom":
            from .aegis_axiom import EvidenceDiff, diff_reports, load_graph

            current = load_graph(args.graph, args.graph_sha256,
                                 as_of=datetime.fromisoformat(args.as_of))
            diff: tuple[EvidenceDiff, ...] = ()
            if args.before:
                previous = load_graph(args.graph, args.graph_sha256,
                                      as_of=datetime.fromisoformat(args.before))
                diff = diff_reports(previous, current)
            raw = canonical_json({"report": current, "diff": diff})
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-mirage":
            from .aegis_mirage import run_mirage

            rehearsal = run_mirage()
            raw = canonical_json(rehearsal)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0 if rehearsal.passed else 1
        if args.command == "aegis-verify-registration":
            from .aegis_registration import verify_registration

            registration = verify_registration(
                args.plan, args.plan_sha256, args.trust, args.trust_sha256,
                args.approval, args.approval_sha256,
                as_of=datetime.fromisoformat(args.as_of),
            )
            raw = canonical_json(registration)
            publish_private_artifact(args.out, raw.encode())
            print(raw)
            return 0
        if args.command == "aegis-record-attempt":
            from .aegis_evidence import record_attempt

            digest = record_attempt(
                plan=args.plan, plan_pin=args.plan_sha256, tape=args.tape,
                tape_pin=args.tape_sha256, as_of=datetime.fromisoformat(args.as_of),
                previous=args.previous_sha256, output=args.out,
            )
            print(canonical_json({"receipt_sha256": digest, "authorizes_orders": False}))
            return 0
        if args.command == "aegis-search-attempts":
            from .aegis_evidence import search_attempts

            matches = search_attempts(tuple(args.receipts), head=args.head, query=args.query)
            print(canonical_json(matches))
            return 0
        if args.command == "aegis-immune":
            from .aegis_immune import build_immune_report

            raw = canonical_json(build_immune_report(
                args.plan, args.plan_sha256, args.tape, args.tape_sha256,
                datetime.fromisoformat(args.as_of),
            ))
        else:
            raw = canonical_json(run_arena(
                args.plan, args.plan_sha256, args.tape, args.tape_sha256,
                datetime.fromisoformat(args.as_of), shared=args.shared_features,
                adaptive=args.adaptive_features,
            ))
        publish_private_artifact(args.out, raw.encode())
        print(raw)
        return 0
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(canonical_json({"ok": False, "reason": type(exc).__name__,
                              "authorizes_orders": False}))
        return 1
