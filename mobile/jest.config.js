/** Logic tests only (domain + repositories against an in-memory SQLite). No UI tests. */
module.exports = {
  testEnvironment: "node",
  testMatch: ["<rootDir>/src/**/__tests__/**/*.test.ts"],
  transform: { "^.+\\.[jt]sx?$": "babel-jest" },
  moduleNameMapper: { "^@/(.*)$": "<rootDir>/src/$1" },
};
