import json
import sqlite3
import unittest

from app.contests import contests
from app.contests import referrals as ref


class Referrals(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA foreign_keys=ON;" + contests.SCHEMA + ref.SCHEMA)
        self.db.execute("BEGIN IMMEDIATE")
        for run in (1,2,3):
            data = dict(start=10,end=20,account=run!=3,groups=[])
            self.db.execute("INSERT INTO runs(id,actor,data) VALUES(?,1,?)",
                            (run,json.dumps(data)))
            self.join(1,run)
        self.code = ref.code_for(self.db,1,1)

    def join(self, n, run=1, now=10):
        result = contests.register(self.db,run,str(n),f"player-{n}",[],now)
        self.assertEqual(result,n)

    def test_links(self):
        link = ref.link_for(self.db,1,1,"@CointBot")
        self.assertEqual(link,"https://t.me/CointBot?start=co_ref_"+self.code)
        self.assertRegex(self.code,r"^[A-Za-z0-9_-]{24}$")
        self.assertEqual(ref.resolve(self.db,self.code),1)
        self.assertNotEqual(ref.code_for(self.db,2,1),self.code)
        self.assertFalse(ref.link_for(self.db,1,1,"CointBot?start=x"))
        self.assertFalse(ref.code_for(self.db,3,1))
        for bad in (None,"1","player-1",self.code+"x"):
            self.assertIsNone(ref.resolve(self.db,bad))

    def test_direct_and_verified(self):
        self.join(2)
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"ok")
        second = ref.code_for(self.db,1,2)
        self.join(3)
        self.assertEqual(ref.claim(self.db,1,second,3,10),"ok")
        self.assertEqual(ref.claim(self.db,1,self.code,3,10),"duplicate")
        self.join(4,now=19)
        self.assertEqual(ref.claim(self.db,1,self.code,4,19),"ok")
        self.db.execute("UPDATE runs SET winners='[]',closed_at=20")
        self.assertEqual(ref.counts(self.db,1,{1,2,3,4}),{1:2,2:1})
        self.assertEqual(ref.counts(self.db,1,{1,3,4}),{1:1})
        self.assertEqual(ref.counts(self.db,1,{2,3}),{2:1})
        self.assertEqual(ref.counts(self.db,2,{1,2,3,4}),{})
        self.db.execute("UPDATE tickets SET excluded=1 WHERE ticket=2")
        self.assertEqual(ref.counts(self.db,1,{1,2,3,4}),{1:1})

    def test_order_and_scope(self):
        self.join(2)
        second = ref.code_for(self.db,1,2)
        self.assertEqual(ref.claim(self.db,1,self.code,1,10),"self")
        self.assertEqual(ref.claim(self.db,1,second,1,10),"order")
        self.assertEqual(ref.claim(self.db,1,self.code,2,11),"order")
        self.join(2,2)
        self.assertEqual(ref.claim(self.db,2,self.code,2,10),"invalid")
        self.join(3)
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"order")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO referrals(run,inviter,guest) VALUES(1,2,1)")
        self.assertEqual(ref.counts(self.db,1,{1,2,3}),{})

    def test_closed_and_unlinked(self):
        self.join(2)
        for now in (9,20):
            self.assertEqual(ref.claim(self.db,1,self.code,2,now),"closed")
        self.db.execute("UPDATE runs SET paused=1")
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"closed")
        self.db.execute("UPDATE runs SET paused=0")
        self.db.execute("UPDATE tickets SET excluded=1 WHERE ticket=1")
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"ineligible")
        self.db.execute("UPDATE tickets SET excluded=0,player=' ' WHERE ticket=1")
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"ineligible")
        self.db.execute("UPDATE tickets SET player='fixed' WHERE ticket=1")
        self.db.execute("UPDATE tickets SET uid='' WHERE ticket=2")
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"ineligible")

    def test_atomic_registration(self):
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")
        self.join(2)
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"ok")
        self.db.rollback()
        self.assertEqual(ref.counts(self.db,1,{1,2}),{})
        self.assertEqual(ref.claim(self.db,1,self.code,2,10),"transaction")


if __name__ == "__main__":
    unittest.main()
