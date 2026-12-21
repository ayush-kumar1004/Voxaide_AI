import assert from 'node:assert/strict';
import { initializeApp, deleteApp } from 'firebase/app';
import { getFirestore, connectFirestoreEmulator, doc, getDoc, setDoc, updateDoc,
  deleteDoc, getDocs, collection } from 'firebase/firestore';

const address = process.env.FIRESTORE_EMULATOR_HOST;
assert.match(address ?? '', /^(localhost|127\.0\.0\.1):\d+$/);
const apps = [];
function client(uid) {
  const app = initializeApp({projectId: 'demo-voxaide'}, uid ?? 'anonymous');
  apps.push(app);
  const db = getFirestore(app);
  const [host, port] = address.split(':');
  connectFirestoreEmulator(db, host, Number(port), uid ? {
    mockUserToken: {sub: uid, email: uid + '@example.com'}
  } : {});
  return db;
}
const denied = promise => assert.rejects(promise, {code: 'permission-denied'});
try {
  const alice = client('alice'), bob = client('bob'), guest = client();
  const profile = {firstName:'Alice', lastName:'A', company:'Test', verified:false,
    email:'alice@example.com', accountType:'business', joinDate:new Date().toISOString()};
  const own = doc(alice, 'users/alice');
  await denied(setDoc(own, {...profile, admin:true}));
  await denied(setDoc(own, {...profile, email:'someone@example.com'}));
  await setDoc(own, profile);
  await updateDoc(own, {phone:'123'});
  assert.equal((await getDoc(own)).data().phone, '123');
  for (const db of [guest, bob]) {
    await denied(getDoc(doc(db,'users/alice')));
    await denied(setDoc(doc(db,'users/alice'),profile));
  }
  await denied(getDocs(collection(alice,'users')));
  await denied(deleteDoc(own));
  for (const patch of [{verified:true},{role:'owner'},{email:'bob@example.com'}])
    await denied(updateDoc(own,patch));
  for (const path of ['companies/a','companies/a/connectors/postgres','company_members/a_alice',
    'contacts/a','orders/a','billing_orders/a']) {
    await denied(getDoc(doc(alice,path)));
    await denied(setDoc(doc(alice,path),{role:'owner'}));
  }
  await denied(setDoc(doc(guest,'contacts/a'),{}));
  console.log('Firestore profile and isolation checks passed');
} finally {
  await Promise.all(apps.map(deleteApp));
}
