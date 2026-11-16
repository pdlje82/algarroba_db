import test from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from 'three';
import {SceneMeshPool} from '../frontend/sceneMeshes.ts';

function resource() {
  const geometry = new THREE.PlaneGeometry(10, 10), map = new THREE.Texture();
  const material = new THREE.MeshBasicMaterial({map});
  const mesh = new THREE.Mesh(geometry, material);
  const disposed = {geometry: 0, material: 0, texture: 0, image: 0};
  geometry.addEventListener('dispose', () => disposed.geometry++);
  material.addEventListener('dispose', () => disposed.material++);
  map.addEventListener('dispose', () => disposed.texture++);
  mesh.userData.disposeImage = () => disposed.image++;
  return {mesh, disposed};
}
const released = {geometry: 1, material: 1, texture: 1, image: 1};
const retained = {geometry: 0, material: 0, texture: 0, image: 0};

test('layout rebuild reuses card GPU resources while cleanup releases only scene ownership', () => {
  const pool = new SceneMeshPool(), first = resource(), scene = new THREE.Group();
  pool.begin(); scene.add(pool.acquire('card:a', 'content', () => first.mesh)); pool.end();
  pool.detach(); assert.equal(scene.children.length, 0); assert.deepEqual(first.disposed, retained);
  pool.begin();
  const reused = pool.acquire('card:a', 'content', () => {throw new Error('Unexpected texture recreation');});
  reused.position.set(50, 80, 6); scene.add(reused); pool.end();
  assert.equal(reused, first.mesh); assert.deepEqual(first.disposed, retained);
  pool.dispose(); assert.deepEqual(first.disposed, released); assert.equal(scene.children.length, 0);
});

test('changed content replaces the texture and releases old image listeners exactly once', () => {
  const pool = new SceneMeshPool(), first = resource(), second = resource();
  pool.begin(); pool.acquire('card:a', 'light', () => first.mesh); pool.end();
  pool.begin(); assert.equal(pool.acquire('card:a', 'dark', () => second.mesh), second.mesh); pool.end();
  assert.deepEqual(first.disposed, released); assert.deepEqual(second.disposed, retained);
  pool.dispose(); pool.dispose();
  assert.deepEqual(first.disposed, released); assert.deepEqual(second.disposed, released);
});

test('removed graph layers release resources instead of accumulating a hidden cache', () => {
  const pool = new SceneMeshPool(), first = resource(), second = resource();
  pool.begin(); pool.acquire('foreground:a', 'a', () => first.mesh); pool.acquire('background:b', 'b', () => second.mesh); pool.end();
  pool.begin(); pool.acquire('foreground:a', 'a', () => first.mesh); pool.end();
  assert.deepEqual(first.disposed, retained); assert.deepEqual(second.disposed, released);
  pool.begin(); pool.end(); assert.deepEqual(first.disposed, released);
  pool.dispose(); assert.deepEqual(first.disposed, released); assert.deepEqual(second.disposed, released);
});

test('a failed replacement leaves the last usable resource intact', () => {
  const pool = new SceneMeshPool(), first = resource();
  pool.begin(); pool.acquire('card:a', 'accepted', () => first.mesh); pool.end();
  pool.begin();
  assert.throws(() => pool.acquire('card:a', 'candidate', () => {throw new Error('Texture failed');}), /Texture failed/);
  assert.deepEqual(first.disposed, retained);
  assert.equal(pool.acquire('card:a', 'accepted', () => {throw new Error('Accepted mesh lost');}), first.mesh);
  pool.end(); pool.dispose(); assert.deepEqual(first.disposed, released);
});
