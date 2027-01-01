from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import numpy as np
from gymnasium.utils.env_checker import check_env

from model.staffing.config import *
from model.staffing.data.store import create_world, build, world, verify
from model.staffing.data.projection import Ledger
from model.staffing.forecasting.panel import panel
from model.staffing.forecasting.models import train_panels, predict
from model.staffing.simulation.world import World, Supply
from model.staffing.env import *
from model.staffing.baselines import choose


class Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=TemporaryDirectory()
        cls.root=Path(cls.tmp.name)/"bundle"
        cfg=config("synthetic",Synthetic).model_copy(update={"seeds":{"evaluation":[14301]}})
        folder=cls.root/"evaluation"/"seed_14301"
        checksum=create_world(folder,14301,"evaluation",cfg,"fixture")
        save(cls.root/"bundle.json",dict(contract=DATA,config=cfg.model_dump(),worlds={"evaluation/seed_14301":checksum}))
        cls.tables=world(cls.root,"evaluation",14301)
        cls.w=World(cls.tables,{},14301,"test")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_d03(self):
        cfg=Synthetic.model_validate(read(self.root/"bundle.json")["config"])
        b=self.root/"replica"
        create_world(b,14301,"evaluation",cfg,"fixture")
        a=self.root/"evaluation"/"seed_14301"
        self.assertEqual(read(a/"manifest.json")["canonical"],read(b/"manifest.json")["canonical"])
        for f in b.glob("*.csv"):
            self.assertEqual(sha(f),sha(a/f.name))
        original=(a/"arrivals.csv").read_bytes()
        try:
            (a/"arrivals.csv").write_bytes(b"broken")
            with self.assertRaises(ValueError):
                world(self.root,"evaluation",14301)
        finally:
            (a/"arrivals.csv").write_bytes(original)

    def test_f01_advance_features(self):
        altered=deepcopy(self.tables)
        for row in altered["simulator_truth"]:
            row["unload"]*=2
        a=panel(Ledger(self.tables),14301)
        b=panel(Ledger(altered),14301)
        self.assertTrue(a.equals(b))
        w=World(altered,{},14301,"test")
        for use in (False,True):
            e1,e2=[InboundStaffingEnv([x],use_forecast=use) for x in (self.w,w)]
            self.assertTrue(np.array_equal(e1.reset()[0][:18],e2.reset()[0][:18]))
            self.assertTrue(np.array_equal(e1.valid_action_mask(),e2.valid_action_mask()))

    def test_w01_w02(self):
        w=deepcopy(self.w)
        w.supply[w.days[0]]=Supply(8,2,3)
        env=InboundStaffingEnv([w],trace=True)
        env.reset()
        self.assertEqual(env.limit,8)
        env.step(6)
        self.assertEqual((env.limit,env.regular),(3,4))
        self.assertFalse(env.valid_action_mask()[4])
        env.step(2)
        self.assertEqual((env.actual,env.weighted),(60,65))
        self.assertEqual(cost(65,65),455)
        w.supply[w.days[0]]=Supply(0,3,0)
        env.reset()
        self.assertEqual(env.step(4)[4]["rejected"],True)
        self.assertEqual(env.limit,0)

    def test_r01_r02(self):
        self.assertEqual([[cost(d,h,k) for k in (3,6,12)] for d,h in [(300,40),(180,50),(150,60)]],
                         [[420,540,780],[330,480,780],[330,510,870]])
        self.assertLess(loss(0,1e9,1000),loss(1,0,1000))
        env=InboundStaffingEnv([self.w],k=10000,trace=True)
        env.reset()
        for i in range(2*len(self.w.days)):
            env.step(choose("Fixed-4",env,None))
        self.assertFalse(env.sim.open)
        self.assertEqual(env.rejected,0)
        self.assertAlmostEqual(env.rewards,-loss(env.sim.breaches,env.secondary,env.k),6)
        self.assertAlmostEqual(sum(r["drivers"] for r in env.logs),env.sim.wait,6)

    def test_m01(self):
        for enabled in (True,False):
            check_env(InboundStaffingEnv([self.w],use_forecast=enabled),skip_render_check=True)

    def test_masked_dqn_exploration_targets_and_stale_model(self):
        import torch
        from model.staffing.agents import MaskableDoubleDQN, _mask_from_obs_tensor, load_agent_policy, save_agent
        w=deepcopy(self.w)
        w.supply[w.days[0]]=Supply(8,2,3)
        env=InboundStaffingEnv([w])
        agent=MaskableDoubleDQN("MlpPolicy",env,buffer_size=16,seed=11,device="cpu")
        agent._last_obs=np.stack([env.reset()[0],env.step(6)[0]])
        limits=np.array([8,3])
        mask=_mask_from_obs_tensor(torch.as_tensor(agent._last_obs),W.max_headcount)
        self.assertTrue(np.array_equal(mask.numpy(),np.arange(W.max_headcount+1)<=limits[:,None]))
        for _ in range(40):
            actions,_=agent._sample_action(100)
            self.assertTrue(np.all((actions>=0)&(actions<=limits)))
        with torch.no_grad():
            agent.q_net.q_net[-1].weight.zero_()
            agent.q_net.q_net[-1].bias.copy_(torch.arange(W.max_headcount+1))
        agent.exploration_rate=0
        self.assertTrue(np.array_equal(agent._sample_action(0)[0],limits))
        obs, _ = env.reset()
        valid_path = self.root / "valid-dqn.zip"
        save_agent(agent, valid_path)
        loaded = load_agent_policy("dqn", valid_path)
        self.assertEqual(loaded(obs, env.valid_action_mask()), 8)
        env.step(6)
        self.assertEqual(loaded(agent._last_obs[1], env.valid_action_mask()), 3)
        agent.contract_id="stale"
        file=self.root/"incompatible.zip"
        agent.save(file)
        with self.assertRaisesRegex(ValueError,"Incompatible"):
            load_agent_policy("dqn",file)

    def test_no_unpaid_tail_on_exhaustion(self):
        w=deepcopy(self.w)
        w.supply={d:Supply(0,0,0) for d in w.days}
        env=InboundStaffingEnv([w])
        env.reset()
        with self.assertRaisesRegex(RuntimeError,"Incomplete drain"):
            for _ in range(2*len(w.days)):
                env.step(0)
        self.assertTrue(env.sim.open)
        self.assertGreater(env.sim.wait,0)

    def test_closure_does_not_disclose_unpublished_cap(self):
        holiday = W.model_copy(update={"closures": T.stress_closures})
        with self.assertRaisesRegex(ValueError, "Cap unpublished"):
            World(self.tables, {}, 14301, "test", holiday)

        from model.staffing.evaluation.study import closure_inputs
        from model.staffing.evaluation.audit import audit_requests
        snapshot = digest(self.tables)
        derived = closure_inputs(self.tables, holiday)
        cap = next(x for x in derived["workforce"] if x["day"] == "2026-03-16")
        self.assertEqual(instant(cap["published_at"]), hours(date(2026,3,12))[1] - 1)
        World(derived, {}, 14301, "test", holiday)
        self.assertEqual(snapshot, digest(self.tables))
        audit_requests(derived)
        with self.assertRaisesRegex(ValueError, "unresolved disposition"):
            audit_requests(dict(derived, arrivals=derived["arrivals"][1:]))
