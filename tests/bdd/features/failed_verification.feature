Feature: Verification gates promotion
  Failed verification prevents promotion, and negative evidence is retained.

  Scenario: A candidate that fails verification is never admitted or authorized
    Given an empty capability registry
    And a backend that proposes an incorrect solution for family "data.number.abs_sum"
    When a task of that family is submitted to the engine
    Then the submission status is "error"
    And verification failed with recorded negative evidence
    And the registry holds no capability for the family signature
    And the engine made no unauthorized authorization

  Scenario: A capability without passing evidence cannot be authorized
    Given a registry holding an unverified candidate capability for "data.string.upper_join"
    When an authorization is attempted for that capability
    Then the authorization is refused
    And the refusal names the missing evidence
