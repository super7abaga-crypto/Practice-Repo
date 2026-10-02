"use strict";
// A tiny flat-file "database" so the project runs with zero setup.
// Everything lives in data/db.json. Swap this module out for a real
// database (Postgres, MySQL, MongoDB...) later without touching the routes,
// as long as the same function names keep returning the same shapes.

const fs = require("fs");
const path = require("path");

const DB_PATH = path.join(__dirname, "..", "data", "db.json");

function readDB(){
  try{
    const raw = fs.readFileSync(DB_PATH, "utf8");
    return JSON.parse(raw);
  }catch(e){
    return { users: {}, orders: [], storeSms: [] };
  }
}

function writeDB(db){
  fs.writeFileSync(DB_PATH, JSON.stringify(db, null, 2), "utf8");
}

function getUsers(){ return readDB().users; }
function getUserByEmail(email){ return readDB().users[email] || null; }
function saveUser(user){
  const db = readDB();
  db.users[user.email] = user;
  writeDB(db);
}

function getOrders(){ return readDB().orders; }
function getOrdersForUser(email){ return readDB().orders.filter(o=>o.user===email); }
function addOrder(order){
  const db = readDB();
  db.orders.unshift(order);
  writeDB(db);
}

function getStoreSms(){ return readDB().storeSms; }
function addStoreSms(entry){
  const db = readDB();
  db.storeSms.unshift(entry);
  writeDB(db);
}

module.exports = {
  getUsers, getUserByEmail, saveUser,
  getOrders, getOrdersForUser, addOrder,
  getStoreSms, addStoreSms,
};
