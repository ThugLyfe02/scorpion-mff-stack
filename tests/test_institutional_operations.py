import datetime as dt
import ssl
import tempfile
import threading
import time
import unittest
from pathlib import Path
from cryptography import x509
from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PrivateFormat,NoEncryption
from institutional.research.authority_tls import context_from_config
from institutional.research.custody import EnrollmentAuthority,serve,request_remote,envelope
from institutional.research.native_dbn import decode,reconcile
from institutional.research.operational_gate import evaluate,REQUIRED
from institutional.research.surface import calibrate,interpolate
from institutional.research.risk import european
from test_institutional_frontier import BASE,END,definitions


def cert(root,name,issuer=None,server=False):
    key=Ed25519PrivateKey.generate()
    subject=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,name)])
    now=dt.datetime.now(dt.timezone.utc)
    b=x509.CertificateBuilder().subject_name(subject).issuer_name(issuer[0].subject if issuer else subject)
    b=b.public_key(key.public_key()).serial_number(x509.random_serial_number())
    b=b.not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(days=1))
    b=b.add_extension(x509.BasicConstraints(ca=issuer is None,path_length=None),critical=True)
    if issuer:
        b=b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH]),critical=False)
        if server:b=b.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]),critical=False)
    certificate=b.sign(issuer[1] if issuer else key,None)
    (root/f"{name}.pem").write_bytes(certificate.public_bytes(Encoding.PEM))
    p=root/f"{name}.key";p.write_bytes(key.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption()));p.chmod(0o600)
    return certificate,key


class Operations(unittest.TestCase):
    def test_mtls_and_signed_authority(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);ca=cert(root,"ca");cert(root,"server",ca,True);cert(root,"client",ca)
            other=cert(root,"other");cert(root,"wrongclient",other)
            def config(name,ca="ca"):
                return {"ca":f"{ca}.pem","certificate":f"{name}.pem","private_key":f"{name}.key"}
            key=Ed25519PrivateKey.generate();worker=Ed25519PrivateKey.generate()
            authority=EnrollmentAuthority(root/"authority.sqlite",key,{"worker":worker.public_key()},
                                          {("GLBX.MDP3",1,101):"asset"})
            ctx=context_from_config(root,config("server"),server=True)
            server=serve(authority,tls_context=ctx)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                base=f"https://localhost:{server.server_port}"
                p={"worker":"worker","nonce":"a"*64,"dataset":"GLBX.MDP3","publisher":1,"instrument":101,
                   "start_ns":1,"split_ns":2,"end_ns":3,"plan":"b"*64,"issued_ns":time.time_ns()}
                request=envelope(p,worker,"reserve-research")
                def call(context):
                    return request_remote(base,"/reserve",request,key.public_key(),"research-enrollment",tls_context=context)
                with self.assertRaises(OSError): call(ssl.create_default_context(cafile=str(root/"ca.pem")))
                with self.assertRaises(OSError): call(context_from_config(root,config("wrongclient"),server=False))
                with self.assertRaises(OSError): call(context_from_config(root,config("wrongclient","other"),server=False))
                result=call(context_from_config(root,config("client"),server=False))
                self.assertEqual(result["payload"]["asset"],"asset")
                with self.assertRaises(OSError):call(context_from_config(root,config("client"),server=False))
            finally:
                server.shutdown();server.server_close();thread.join()
            with self.assertRaises(PermissionError):serve(authority,host="0.0.0.0")
            (root/"client.key").chmod(0o644)
            with self.assertRaises(PermissionError):context_from_config(root,config("client"),server=False)

    def test_depth_schema(self):
        import databento_dbn as d
        m=d.Metadata(dataset="GLBX.MDP3",start=BASE,end=END,stype_in=d.SType.RAW_SYMBOL,
                     stype_out=d.SType.INSTRUMENT_ID,schema=d.Schema.MBP_10,symbols=["SYNTH_A"])
        def raw(deep_size):
            pair=[d.BidAskPair(100000000000-i*10000,100001000000+i*10000,deep_size if i==9 else 1,1,1,1) for i in range(10)]
            return m.encode()+bytes(d.MBP10Msg(1,101,BASE,100000000000,1,d.Action.ADD,d.Side.BID,0,BASE+1,flags=128,levels=pair))
        args={"dataset":"GLBX.MDP3","modeled_delay_ns":1,"schema":"mbp-10"}
        rows=decode(raw(1),definitions(),**args)
        r=reconcile(raw(1),definitions(),rows,**args)
        changed=reconcile(raw(2),definitions(),rows,**args)
        self.assertNotEqual(r["depth_root"],changed["depth_root"])
        self.assertEqual(r["row_root"],changed["row_root"])
        self.assertFalse(r["depth_fill_authority"])
        with self.assertRaises(ValueError):decode(raw(1)[:-1],definitions(),**args)
        with self.assertRaises(ValueError):decode(raw(1),definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)

    def test_surface_structure(self):
        quotes=[]
        for t in (0.5,1.0):
            for k in (90,100,110):
                for right in ("CALL","PUT"):
                    mid=european(100,k,t,0.2,0,0,right)["value"]
                    quotes.append(dict(instrument=f"{t}-{k}-{right}",underlying="SPY",spot=100,strike=k,years=t,
                        rate=0,dividend=0,right=right,bid=mid-.001,ask=mid+.001,event_ns=10,available_ns=11,evidence="a"*64))
        report=calibrate(quotes,as_of_ns=12,max_age_ns=10)
        self.assertTrue(report["observed_node_checks_pass"],report["violations"])
        v=interpolate(report,underlying="SPY",years=.5,log_moneyness=.02)
        self.assertAlmostEqual(v["iv_mid"],.2,places=6)
        self.assertFalse(v["tradable_quote"])
        with self.assertRaises(ValueError):interpolate(report,underlying="SPY",years=.5,log_moneyness=.5)
        quotes[0]["bid"]+=.25;quotes[0]["ask"]+=.25
        report=calibrate(quotes,as_of_ns=12,max_age_ns=10)
        self.assertFalse(report["observed_node_checks_pass"])
        with self.assertRaises(PermissionError):interpolate(report,underlying="SPY",years=.5,log_moneyness=.02)

    def test_gate_no_implicit_authority(self):
        private={r:Ed25519PrivateKey.generate() for r in REQUIRED}
        keys={r:k.public_key() for r,k in private.items()}
        report=evaluate({},keys,deployment="shadow",now_ns=10)
        self.assertFalse(report["all_attestations_current"])
        att={r:envelope(dict(deployment="shadow",control=r,evidence="a"*64,issued_ns=1,expires_ns=20,
                              disposition="VERIFIED"),private[r],f"operational-{r}") for r in REQUIRED}
        report=evaluate(att,keys,deployment="shadow",now_ns=10)
        self.assertTrue(report["all_attestations_current"])
        self.assertFalse(report["execution_authority"])
        self.assertFalse(evaluate(att,keys,deployment="shadow",now_ns=21)["all_attestations_current"])
        keys[REQUIRED[0]]=keys[REQUIRED[1]]
        with self.assertRaises(PermissionError):evaluate(att,keys,deployment="shadow",now_ns=10)

    def test_metadata_budget_without_download(self):
        from institutional.research.provider_preflight import estimate
        class Metadata:
            def list_schemas(self,dataset):return ["mbp-1","mbp-10"]
            def get_record_count(self,**args):return 250
            def get_cost(self,**args):return 2.5
        args=dict(dataset="GLBX.MDP3",schema="mbp-10",symbols=["ESM7"],start_ns=BASE,
                  end_ns=END,max_rows=100,max_cost_usd=10)
        r=estimate(Metadata(),**args)
        self.assertFalse(r["within_budget"])
        self.assertFalse(r["download_authorized"])
        args["max_rows"]=300
        self.assertTrue(estimate(Metadata(),**args)["within_budget"])
        with self.assertRaises(PermissionError):estimate(Metadata(),**{**args,"schema":"mbo"})
