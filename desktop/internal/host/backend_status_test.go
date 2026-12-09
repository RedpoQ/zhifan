package host

import (
	"encoding/json"
	"testing"
)

// D1 + §5.3: the five compatibility keys are always present, with fixed values.
//
// `desktop-api.ts` declares every one of them and `LocalServiceDiagnostics.tsx`
// reads them, so "still output the key" is a published behaviour, not a detail. The
// check marshals the value, because it is the JSON the page sees that matters.
func TestCompatAnswersAllFiveKeysWithTheirFixedValues(t *testing.T) {
	cases := []struct {
		label    string
		healthy  bool
		hasChild bool
		portUsed bool
		health   *string
	}{
		{"running", true, true, true, nil},
		{"child without health", false, true, false, strPtr(HealthCheckFailedMessage)},
		{"no child", false, false, false, nil},
		{"healthy without a recorded child", true, false, true, nil},
	}

	for _, c := range cases {
		raw, err := json.Marshal(CompatFor(c.healthy, c.hasChild))
		if err != nil {
			t.Fatalf("%s: marshal: %v", c.label, err)
		}
		var fields map[string]any
		if err := json.Unmarshal(raw, &fields); err != nil {
			t.Fatalf("%s: unmarshal: %v", c.label, err)
		}
		for _, key := range []string{"port", "port_in_use", "command", "cwd", "last_health_error"} {
			if _, ok := fields[key]; !ok {
				t.Errorf("%s: the key %q is missing from %s", c.label, key, raw)
			}
		}
		if got := fields["port"]; got != float64(DefaultBackendPort) {
			t.Errorf("%s: port = %v, want %d", c.label, got, DefaultBackendPort)
		}
		if got := fields["port_in_use"]; got != c.portUsed {
			t.Errorf("%s: port_in_use = %v, want %v", c.label, got, c.portUsed)
		}
		// D1 does not implement these two: null is the answer, not a path.
		if fields["command"] != nil || fields["cwd"] != nil {
			t.Errorf("%s: command/cwd = %v/%v, want null", c.label, fields["command"], fields["cwd"])
		}
		if c.health == nil {
			if fields["last_health_error"] != nil {
				t.Errorf("%s: last_health_error = %v, want null", c.label, fields["last_health_error"])
			}
		} else if fields["last_health_error"] != *c.health {
			t.Errorf("%s: last_health_error = %v, want %q", c.label, fields["last_health_error"], *c.health)
		}
	}
}

// The contract states one relation exactly: `port_in_use` equals healthy.
func TestPortInUseIsHealthy(t *testing.T) {
	if !CompatFor(true, true).PortInUse {
		t.Error("a healthy backend reports port_in_use")
	}
	if CompatFor(false, true).PortInUse {
		t.Error("an unhealthy backend must not report port_in_use")
	}
}

// A fresh value must not share the error string with a later one, or a caller that
// mutates it would change every snapshot.
func TestHealthErrorIsPerSnapshot(t *testing.T) {
	first := CompatFor(false, true)
	second := CompatFor(false, true)
	if first.LastHealthError == nil || second.LastHealthError == nil {
		t.Fatal("both snapshots must carry the message")
	}
	if first.LastHealthError == second.LastHealthError {
		t.Error("the two snapshots share one string")
	}
	*first.LastHealthError = "changed"
	if *second.LastHealthError != HealthCheckFailedMessage {
		t.Errorf("mutating one snapshot changed another: %q", *second.LastHealthError)
	}
}

func strPtr(s string) *string { return &s }
