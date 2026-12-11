import unittest
from bson.objectid import ObjectId

from models import _to_objectid
from routes import app


class BasicTests(unittest.TestCase):
    def test_objectid_conversion(self):
        oid = ObjectId()
        self.assertEqual(_to_objectid(str(oid)), oid)
        self.assertEqual(_to_objectid(oid), oid)
        self.assertIsNone(_to_objectid("id-invalido"))

    def test_public_routes(self):
        app.config["TESTING"] = True
        client = app.test_client()
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/buscar").status_code, 200)
        self.assertEqual(client.get("/carrinho").status_code, 200)


if __name__ == "__main__":
    unittest.main()
